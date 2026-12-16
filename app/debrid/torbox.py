"""Cliente TorBox (segundo proveedor): no filtra por nombre de fichero como RD (error 35).

Medido en vivo (2026-10-06): 300 peticiones/min (`x-ratelimit-*`, `retry-after` ante 429);
`checkcached` dice si un torrent está en caché SIN añadirlo (hasta ~100 hashes por petición,
con la lista de ficheros); `createtorrent` sobre algo cacheado tarda ~0,5 s ("Found Cached
Torrent") y queda `download_finished`; el enlace de `requestdl` (CDN, admite rangos) no lleva
el nombre del fichero en la URL.

Opcional y con degradación: sin clave, con la clave rechazada o con el plan caducado se
desactiva (un aviso en el log) y el addon sigue solo con RD.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import httpx

from app.cache import TTLCache
from app.debrid.base import Dead, DebridError, NotCached, Resolved, pick_file
from app.debrid.ratelimit import RateLimiter

log = logging.getLogger(__name__)

API = "https://api.torbox.app/v1/api"
CHECK_BATCH = 100
CACHE_TTL = 600  # TorBox actualiza su caché cada 600 s
AUTH_ERRORS = {"AUTH_ERROR", "NO_AUTH", "BAD_TOKEN", "PLAN_RESTRICTED_FEATURE"}
FAILED_STATES = {"error", "failed"}


class TorBox:
    name = "tb"

    def __init__(
        self,
        key: str,
        client: httpx.AsyncClient,
        poll_timeout: float = 10.0,
        poll_interval: float = 1.0,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.key = key
        self.client = client
        self.poll_timeout = poll_timeout
        self.poll_interval = poll_interval
        self.limiter = limiter or RateLimiter(240)  # margen bajo las 300/min
        self.enabled = bool(key)
        self.expires_at: float | None = None  # fin del plan (epoch), según /user/me
        self._cached = TTLCache(ttl=CACHE_TTL, maxsize=20000)  # infohash → ficheros | None
        self._account = TTLCache(ttl=60, maxsize=1)  # hashes de la cuenta
        self._in_use: set[str] = set()  # reproducidos: inspect() no los borra

    @property
    def active(self) -> bool:
        if self.enabled and self.expires_at is not None and time.time() >= self.expires_at:
            self.disable("el plan ha caducado")
        return self.enabled

    def disable(self, reason: str) -> None:
        if self.enabled:
            log.warning("TorBox desactivado (%s): sigo solo con Real-Debrid", reason)
        self.enabled = False

    async def _req(self, method: str, path: str, auth: bool = True, **kw: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.key}"} if auth else {}
        for attempt in range(2):
            await self.limiter.acquire()
            try:
                r = await self.client.request(
                    method, API + path, headers=headers, timeout=kw.pop("timeout", 15), **kw
                )
            except httpx.HTTPError as e:
                raise DebridError(f"TorBox no responde: {e}") from e
            if r.status_code == 429 and attempt == 0:
                wait = min(float(r.headers.get("retry-after", 5)), 60.0)
                log.info("TorBox 429 en %s: espero %.0f s", path, wait)
                await asyncio.sleep(wait)
                continue
            try:
                body = r.json()
            except ValueError:
                body = {}
            error = body.get("error") if isinstance(body, dict) else None
            if r.status_code in (401, 403) or error in AUTH_ERRORS:
                self.disable(f"{r.status_code} {error or ''}".strip())
                raise DebridError(f"TorBox rechaza la cuenta: {error or r.status_code}", 503)
            if r.status_code >= 400 or not body.get("success", False):
                raise DebridError(
                    f"TorBox {r.status_code} en {path}: {error}: {body.get('detail')}"
                )
            return body.get("data")
        raise DebridError(f"TorBox: demasiadas peticiones en {path}", 503)

    async def check_account(self) -> None:
        """Al arrancar: clave válida y plan de pago vigente; si no, se desactiva."""
        if not self.enabled:
            log.info("TorBox: sin TORBOX_API_KEY; solo Real-Debrid")
            return
        try:
            me = await self._req("GET", "/user/me") or {}
        except DebridError as e:
            if self.enabled:  # error de red: se reintentará al usarlo
                log.warning("TorBox: no pude comprobar la cuenta: %s", e)
            return
        if not me.get("plan"):
            self.disable("cuenta sin plan de pago")
            return
        if exp := me.get("premium_expires_at"):
            try:
                self.expires_at = datetime.fromisoformat(exp.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        log.info("TorBox activo (plan %s, hasta %s)", me.get("plan"), exp or "?")
        _ = self.active  # por si ya ha caducado

    async def cached(self, hashes: list[str]) -> dict[str, list[dict]]:
        """{infohash: ficheros} de los que están en caché en TorBox (sin añadirlos)."""
        if not self.active:
            return {}
        hashes = list(dict.fromkeys(h.lower() for h in hashes))
        out: dict[str, list[dict]] = {}
        todo = []
        for h in hashes:
            hit = self._cached.get(h)
            if hit is None:
                todo.append(h)
            elif hit:
                out[h] = hit
        for i in range(0, len(todo), CHECK_BATCH):
            chunk = todo[i : i + CHECK_BATCH]
            data = await self._req(
                "GET",
                "/torrents/checkcached",
                params={"hash": ",".join(chunk), "format": "object", "list_files": "true"},
            )
            data = data if isinstance(data, dict) else {}
            for h in chunk:
                files = (data.get(h) or {}).get("files") or []
                found = h in data
                self._cached.set(h, files if found else [])
                if found:
                    out[h] = files
        return out

    async def _info(self, torrent_id: int) -> dict:
        data = await self._req(
            "GET", "/torrents/mylist", params={"id": torrent_id, "bypass_cache": "true"}
        )
        return data if isinstance(data, dict) else {}

    async def resolve(self, infohash: str, ep: int | None, season: int | None) -> Resolved:
        """Torrent de la cuenta (o nuevo) → fichero del episodio → enlace directo. Si no está
        descargado en `poll_timeout`, NotCached (y se queda descargando en la cuenta)."""
        self._in_use.add(infohash.lower())  # lo que reproduces no se borra al inspeccionar
        url, _ = await self._link(infohash, ep, season)
        return url

    async def account_hashes(self) -> set[str]:
        """Hashes que ya estaban en la cuenta (sin `bypass_cache`: ~0,7 s; con él, ~5 s)."""
        if (hit := self._account.get("all")) is not None:
            return hit
        data = await self._req("GET", "/torrents/mylist")
        hashes = {str(t.get("hash", "")).lower() for t in data or [] if isinstance(t, dict)}
        self._account.set("all", hashes)
        return hashes

    async def delete(self, torrent_id: int) -> None:
        try:
            await self._req(
                "POST",
                "/torrents/controltorrent",
                json={"torrent_id": torrent_id, "operation": "delete"},
            )
        except DebridError as e:
            log.warning("TorBox: no pude borrar el torrent %s: %s", torrent_id, e)

    async def inspect(
        self,
        infohash: str,
        ep: int | None,
        season: int | None,
        fn: Callable[[str], Awaitable[None]],
    ) -> None:
        """Enlace temporal para mirar el vídeo (`fn(url)`); borra de la cuenta lo que se
        añadió solo para esto (nunca lo que ya estaba ni lo que se está reproduciendo)."""
        infohash = infohash.lower()
        mine = infohash in await self.account_hashes()
        url, tid = await self._link(infohash, ep, season)
        try:
            await fn(url)
        finally:
            if not mine and infohash not in self._in_use:
                await self.delete(tid)

    async def _link(
        self, infohash: str, ep: int | None, season: int | None
    ) -> tuple[Resolved, int]:
        if not self.active:
            raise DebridError("TorBox no está disponible", 503)
        infohash = infohash.lower()
        # Si ya está en la cuenta, createtorrent devuelve el mismo id (0,4 s medidos); buscarlo
        # en mylist con bypass_cache tardaba ~5 s.
        data = await self._req(
            "POST",
            "/torrents/createtorrent",
            data={"magnet": f"magnet:?xt=urn:btih:{infohash}", "allow_zip": "false"},
        )
        tid = (data or {}).get("torrent_id")
        if tid is None:
            raise DebridError("TorBox no devolvió el torrent creado")
        deadline = time.monotonic() + self.poll_timeout
        while True:
            info = await self._info(tid)
            if info.get("download_finished") or info.get("download_present"):
                break
            state = str(info.get("download_state") or "")
            if state.lower() in FAILED_STATES:
                raise Dead(f"TorBox marcó el torrent como '{state}'")
            if time.monotonic() >= deadline:
                pct = round(float(info.get("progress") or 0) * 100, 1)
                raise NotCached(f"No está en caché de TorBox: {state} ({pct}%).", pct)
            await asyncio.sleep(self.poll_interval)
        files = [
            {"path": f.get("name", ""), "bytes": f.get("size", 0), "id": f.get("id"),
             "short": f.get("short_name") or f.get("name", "").rsplit("/", 1)[-1]}
            for f in info.get("files") or []
        ]  # fmt: skip
        f = pick_file(files, ep, season)
        if f is None:
            raise Dead(f"No encuentro el episodio {ep} dentro del torrent (TorBox)")
        url = await self._req(
            "GET",
            "/torrents/requestdl",
            auth=False,
            params={"token": self.key, "torrent_id": tid, "file_id": f["id"]},
        )
        if not isinstance(url, str) or not url.startswith("http"):
            raise DebridError("TorBox no devolvió un enlace")
        return Resolved(url, f["short"]), tid
