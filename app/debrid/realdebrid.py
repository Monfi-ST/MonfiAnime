"""Cliente Real-Debrid: torrent (reutilizado o nuevo) → fichero del episodio → enlace directo."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from app.cache import TTLCache
from app.debrid.base import (
    ERR_INFRINGING,
    Blocked,
    Dead,
    DebridError,
    NotCached,
    Unavailable,
    is_video,
    pick_file,
)
from app.debrid.ratelimit import RateLimiter

log = logging.getLogger(__name__)

API = "https://api.real-debrid.com/rest/1.0"
FAILED = {"magnet_error", "error", "virus", "dead"}

# Códigos de error de RD (https://api.real-debrid.com/, "Error codes")
ERR_HOSTER_UNAVAILABLE = 19
ERR_TOO_MANY_ACTIVE = 21
ERR_TOO_MANY_REQUESTS = 34
ERR_FAIR_USAGE = 36
BUSY_PAUSE = {ERR_TOO_MANY_ACTIVE: 120.0, ERR_FAIR_USAGE: 1800.0, ERR_TOO_MANY_REQUESTS: 60.0}
RETRY_DELAYS = (2.0, 4.0)  # ante 429 / código 34
UNAVAILABLE_RETRY = 1.0  # espera antes de reintentar unrestrict ante el código 19


RDError = DebridError  # nombre histórico


class HosterUnavailable(RDError):
    """Error 19 en una llamada concreta (temporal). `torrent_id` lo rellena quien lo detecta."""

    def __init__(self, message: str) -> None:
        super().__init__(message, 503, ERR_HOSTER_UNAVAILABLE)
        self.torrent_id: str | None = None


class RDBusy(RDError):
    """Límite temporal de RD (21, 34, 36): hay que esperar `retry_after` segundos."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message, 503, code)
        self.retry_after = BUSY_PAUSE.get(code, 60.0)


def selected_links(info: dict) -> list[tuple[dict, str]]:
    """`links` corresponde, en orden, a los ficheros con selected == 1."""
    selected = [f for f in info.get("files", []) if f.get("selected") == 1]
    links = info.get("links", [])
    if len(selected) != len(links):
        return []
    return list(zip(selected, links, strict=True))


class RealDebrid:
    name = "rd"

    def __init__(
        self,
        token: str,
        client: httpx.AsyncClient,
        poll_timeout: float = 10.0,
        poll_interval: float = 1.0,
        limiter: RateLimiter | None = None,
        add_limiter: RateLimiter | None = None,
    ) -> None:
        self.client = client
        self.headers = {"Authorization": f"Bearer {token}"}
        self.poll_timeout = poll_timeout
        self.poll_interval = poll_interval
        self.limiter = limiter or RateLimiter(240, burst=(3, 1.0))
        self.add_limiter = add_limiter or RateLimiter(1, period=1.5)
        self._account = TTLCache(ttl=5 * 60, maxsize=1)

    async def _req(self, method: str, path: str, retry_429: bool = True, **kw: Any) -> Any:
        delays = RETRY_DELAYS if retry_429 else ()
        for attempt in range(len(delays) + 1):
            await self.limiter.acquire()
            try:
                r = await self.client.request(method, API + path, headers=self.headers, **kw)
            except httpx.HTTPError as e:
                raise RDError(f"Real-Debrid no responde: {e}") from e
            if r.status_code == 401:
                raise RDError("RD_TOKEN inválido o caducado", 401)
            if r.status_code < 400:
                return None if r.status_code == 204 or not r.content else r.json()
            try:
                err = r.json()
            except ValueError:
                err = {"error": r.text[:200]}
            code = err.get("error_code")
            msg = f"Real-Debrid {r.status_code} en {path}: {err.get('error')} (code {code})"
            if r.status_code == 429 or code == ERR_TOO_MANY_REQUESTS:
                if attempt < len(delays):
                    await asyncio.sleep(delays[attempt])
                    continue
                raise RDBusy(msg, ERR_TOO_MANY_REQUESTS)
            if code == ERR_INFRINGING:
                raise Blocked(msg)
            if code == ERR_HOSTER_UNAVAILABLE:
                raise HosterUnavailable(msg)
            if code in (ERR_TOO_MANY_ACTIVE, ERR_FAIR_USAGE):
                raise RDBusy(msg, code)
            raise RDError(msg, code=code)
        raise AssertionError("inalcanzable")

    async def account_torrents(self, fresh: bool = False) -> list[dict]:
        """Lista de torrents de la cuenta (cacheada 5 min)."""
        if not fresh and (hit := self._account.get("all")) is not None:
            return hit
        found: list[dict] = []
        page = 1
        while True:
            batch = await self._req("GET", "/torrents", params={"page": page, "limit": 1000})
            found += batch or []
            if not batch or len(batch) < 1000:
                break
            page += 1
        self._account.set("all", found)
        return found

    async def downloaded_hashes(self) -> set[str]:
        return {
            t["hash"].lower()
            for t in await self.account_torrents()
            if t.get("status") == "downloaded"
        }

    async def find_torrents(self, infohash: str, fresh: bool = True) -> list[dict]:
        return [
            t for t in await self.account_torrents(fresh) if t.get("hash", "").lower() == infohash
        ]

    async def info(self, torrent_id: str) -> dict:
        return await self._req("GET", f"/torrents/info/{torrent_id}")

    async def add_magnet(self, infohash: str) -> str:
        await self.add_limiter.acquire()
        # Sin reintentos rápidos: cada intento (incluso los rechazados) gasta del límite.
        data = await self._req(
            "POST",
            "/torrents/addMagnet",
            retry_429=False,
            data={"magnet": f"magnet:?xt=urn:btih:{infohash}"},
        )
        self._account.pop("all")
        return data["id"]

    async def select_videos(self, info: dict) -> None:
        ids = [str(f["id"]) for f in info.get("files", []) if is_video(f["path"])]
        if not ids:
            raise Dead("El torrent no contiene ficheros de vídeo")
        await self._req(
            "POST", f"/torrents/selectFiles/{info['id']}", data={"files": ",".join(ids)}
        )

    async def delete(self, torrent_id: str) -> None:
        try:
            await self._req("DELETE", f"/torrents/delete/{torrent_id}")
        except RDError as e:
            log.warning("No se pudo borrar %s: %s", torrent_id, e)
        self._account.pop("all")

    async def unrestrict(self, link: str) -> str:
        data = await self._req("POST", "/unrestrict/link", data={"link": link})
        return data["download"]

    def _link_for(self, info: dict, ep: int | None, season: int | None) -> str | None:
        # Se elige entre TODOS los ficheros; si el elegido no está seleccionado, no hay link.
        f = pick_file(info.get("files", []), ep, season)
        if f is None:
            return None
        return next((link for sel, link in selected_links(info) if sel["id"] == f["id"]), None)

    async def _unrestrict_retry(self, link: str, torrent_id: str) -> str:
        """unrestrict con un reintento ante el error 19 (hoster_unavailable)."""
        try:
            return await self.unrestrict(link)
        except HosterUnavailable:
            log.info("hoster_unavailable en %s: reintento en %.0f s", torrent_id, UNAVAILABLE_RETRY)
            await asyncio.sleep(UNAVAILABLE_RETRY)
        try:
            return await self.unrestrict(link)
        except HosterUnavailable as e:
            e.torrent_id = torrent_id
            raise

    async def obtain(
        self,
        infohash: str,
        ep: int | None,
        season: int | None,
        timeout: float,
        created: list[str],
        fresh: bool = True,
    ) -> str:
        """Enlace directo del episodio. Añade a `created` los torrents que crea (para que el
        llamante decida si borrarlos). Lanza NotCached, Blocked, Dead, Unavailable o RDBusy.

        Si unrestrict da el error 19 dos veces, se borra ese torrent de la cuenta y se vuelve
        a añadir (RD regenera los enlaces). `timeout` cuenta desde que el torrent está en la
        cuenta: la cola del límite de addMagnet no gasta tiempo (daba falsos "no en caché")."""
        infohash = infohash.lower()
        try:
            return await self._obtain_once(infohash, ep, season, timeout, created, fresh)
        except HosterUnavailable as e:
            log.info("hoster_unavailable persistente: regenero el torrent %s", e.torrent_id)
            if e.torrent_id:
                await self.delete(e.torrent_id)
                if e.torrent_id in created:
                    created.remove(e.torrent_id)
        try:
            return await self._obtain_once(infohash, ep, season, timeout, created, fresh=True)
        except HosterUnavailable as e:
            raise Unavailable(
                f"Real-Debrid: servidor no disponible (código 19): {e}", ERR_HOSTER_UNAVAILABLE
            ) from e

    async def _obtain_once(
        self,
        infohash: str,
        ep: int | None,
        season: int | None,
        timeout: float,
        created: list[str],
        fresh: bool,
    ) -> str:
        # 1) Reutilizar un torrent ya descargado que contenga el episodio.
        existing = await self.find_torrents(infohash, fresh)
        for t in existing:
            if t.get("status") != "downloaded":
                continue
            link = self._link_for(await self.info(t["id"]), ep, season)
            if link:
                log.info("Reutilizando torrent %s", t["id"])
                return await self._unrestrict_retry(link, t["id"])

        # 2) Torrent en curso (no descargado) → seguimos con él; si no, añadir.
        pending = next(
            (t for t in existing if t.get("status") not in FAILED | {"downloaded"}), None
        )
        if pending:
            torrent_id = pending["id"]
        else:
            torrent_id = await self.add_magnet(infohash)
            created.append(torrent_id)
        selected = False
        deadline = time.monotonic() + timeout

        while True:
            info = await self.info(torrent_id)
            status = info.get("status")
            if status == "downloaded":
                link = self._link_for(info, ep, season)
                if not link:
                    raise Dead(f"No encuentro el episodio {ep} dentro del torrent")
                return await self._unrestrict_retry(link, torrent_id)
            if status in FAILED:
                raise Dead(f"Real-Debrid marcó el torrent como '{status}'")
            if status == "waiting_files_selection" and not selected:
                if ep is not None and pick_file(info.get("files", []), ep, season) is None:
                    raise Dead(f"No encuentro el episodio {ep} dentro del torrent")
                await self.select_videos(info)
                selected = True
            if time.monotonic() >= deadline:
                progress = info.get("progress", 0)
                raise NotCached(
                    f"No está en caché de Real-Debrid: {status} ({progress}%).", progress
                )
            await asyncio.sleep(self.poll_interval)

    async def resolve(self, infohash: str, ep: int | None, season: int | None) -> str:
        """Para reproducir: si no está en caché, el torrent se queda descargando en la cuenta."""
        created: list[str] = []
        try:
            return await self.obtain(infohash, ep, season, self.poll_timeout, created)
        except NotCached as e:
            raise NotCached(
                f"{e} Se queda descargando en tu cuenta; prueba más tarde.", e.progress
            ) from e
        except (Blocked, Dead, Unavailable):
            for tid in created:
                await self.delete(tid)
            raise
