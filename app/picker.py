"""Encontrar un torrent que funcione de verdad para reproducirlo ya.

Con TorBox se sabe de antemano qué está en caché. Real-Debrid no lo dice: hay que probar, y de
188 pruebas medidas solo el 9 % estaba listo (60 % bloqueado, 31 % sin descargar). Por eso se
prueban varios a la vez y hasta que se acaba el tiempo, sin dejar nada a medias en la cuenta;
si ninguno está listo, se descarga el que tiene más gente compartiéndolo y se espera con su %.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app import config
from app.debrid.base import Blocked, Dead, DebridError, NotCached, Unavailable
from app.debrid.realdebrid import (
    ERR_FAIR_USAGE,
    ERR_TOO_MANY_ACTIVE,
    RDBusy,
)
from app.probe_store import ProbeStatus

log = logging.getLogger("monfianime.picker")

SEARCH_S = 75.0  # buscando uno listo
BETTER_S = 12.0  # habiendo ya uno que funciona, cuánto insistir con los que se prefieren
BETTER_TRIES = 6
TRY_S = 6.0  # lo cacheado está listo en ~3 s (p90 4,2); lo demás no lo está ni a los 8
PARALLEL = 3
MAX_S = 120.0  # pase lo que pase
DOWNLOAD_S = 300.0
STUCK_S = 45.0  # sin pasar del 0 % en este tiempo, no va a bajar
MIN_SEEDERS = 3
BUSY_S = 5.0
RECHECK_S = 60.0  # un bloqueo más antiguo que esto se vuelve a probar si no hay otra cosa
INSIST = 6  # y si acaba de salir, se insiste una vez con los que más pinta tienen de ir

RESULT = {
    Blocked: ProbeStatus.BLOCKED,
    Dead: ProbeStatus.DEAD,
    NotCached: ProbeStatus.NOT_CACHED,
    Unavailable: ProbeStatus.UNAVAILABLE,
}


class PlayError(Exception):
    """No se puede reproducir (el mensaje va tal cual a la app)."""


@dataclass
class Found:
    rel: object
    it: object
    url: object


def account_problem(e: DebridError) -> str | None:
    """Fallos que son de la cuenta y no del torrent: da igual probar otro."""
    if e.code == ERR_TOO_MANY_ACTIVE:
        return (
            "Tu Real-Debrid tiene demasiadas descargas a medias. "
            "Borra las que no uses en real-debrid.com/torrents"
        )
    if e.code == ERR_FAIR_USAGE:
        return "Real-Debrid ha pausado tu cuenta un rato por mucho uso. Prueba más tarde"
    if e.status_code == 401:
        return "Real-Debrid no acepta tu clave: revísala en Opciones → asistente"
    if e.code in (9, 20):  # permission_denied / hoster_not_free
        return "Tu cuenta de Real-Debrid no tiene premium activo"
    return None


async def link_works(client: httpx.AsyncClient, url: str) -> bool:
    """El servidor del debrid entrega el vídeo (a veces da un enlace que luego no abre)."""
    try:
        async with client.stream(
            "GET", str(url), headers={"Range": "bytes=0-1023"}, timeout=10, follow_redirects=True
        ) as r:
            return r.status_code in (200, 206)
    except httpx.HTTPError as e:
        log.info("Enlace que no abre: %s", type(e).__name__)
        return False


_loose: set[asyncio.Task] = set()  # pruebas que siguen tras encontrar una buena


def _forget(t: asyncio.Task) -> None:
    _loose.discard(t)
    if not t.cancelled():
        t.exception()  # ya no le importa a nadie


class Picker:
    def __init__(self, app_, r, ep: int | None, season: int | None, st, alive: Callable[[], bool]):  # noqa: ANN001, ANN204
        self.app, self.r, self.ep, self.season, self.st = app_, r, ep, season, st
        self.alive = alive
        self.client: httpx.AsyncClient = app_.state.http
        self.store = app_.state.store
        self.tried: set[str] = set()
        self.why: Counter = Counter()
        self.last = ""
        self.recheck: set[str] = set()  # bloqueados a los que se da otra oportunidad
        self.rechecked = False
        self.insisted = False

    def _say(self, text: str) -> None:
        self.st.text = text

    def _refresh(self) -> None:
        """Lo que se haya averiguado mientras tanto (sondeos en segundo plano)."""
        unknown = [it.infohash for _, it in self.r.ranked if it.infohash not in self.r.statuses]
        for h, status in self.store.get_many(unknown).items():
            if h not in self.recheck or status != ProbeStatus.BLOCKED:
                self.r.statuses[h] = status

    def _second_chance(self, order_of: Callable[[bool], list[tuple]]) -> list[tuple]:
        """No queda nada más: los bloqueados de hace un rato, porque Real-Debrid cambia de
        opinión. Primero los que no llevan "WEB-DL"/"WEBRip" en el nombre (lo que más filtra)."""
        if not self.rechecked:
            self.rechecked = True
            blocked = [
                it.infohash for _, it in self.r.ranked
                if self.r.statuses.get(it.infohash) == ProbeStatus.BLOCKED
                and it.infohash not in self.tried
            ]  # fmt: skip
            self.recheck = self.store.checked_before(blocked, RECHECK_S)
            for h in self.recheck:
                self.r.statuses.pop(h, None)
            if self.recheck:
                log.info("App: vuelvo a probar %d que estaban bloqueados", len(self.recheck))
        if order := self._again(order_of):
            return order
        if self.insisted:
            return []
        # 25/12/2026: todo un episodio "bloqueado" y al recargar ya funcionaba.
        self.insisted = True
        blocked = {
            it.infohash for _, it in self.r.ranked
            if self.r.statuses.get(it.infohash) == ProbeStatus.BLOCKED
        }  # fmt: skip
        for h in blocked:
            self.r.statuses.pop(h)
        self.recheck, tried = blocked, self.tried
        self.tried = tried - blocked
        order = self._again(order_of)[:INSIST]
        self.recheck = {x[1].infohash for x in order}
        for h in blocked - self.recheck:
            self.r.statuses[h] = ProbeStatus.BLOCKED
        self.tried |= tried - self.recheck
        self.why["blocked"] -= len(tried & self.recheck)  # se vuelven a contar
        if order:
            log.info("App: todo bloqueado, insisto con %d", len(order))
        return order

    def _again(self, order_of: Callable[[bool], list[tuple]]) -> list[tuple]:
        order = [x for x in order_of(True) if x[1].infohash in self.recheck - self.tried]
        order.sort(key=lambda x: (x[0].source or "").startswith("WEB"))
        return order

    def _failed(self, h: str, e: DebridError) -> None:
        if (text := account_problem(e)) is not None:
            raise PlayError(text) from e
        self.tried.add(h)
        self.last = str(e)
        status = RESULT.get(type(e))
        self.why[status.value if status else "error"] += 1
        if status:
            self.r.statuses[h] = status
        log.info("App: %s no vale (%s)", h[:8], e)

    async def _busy(self, e: RDBusy) -> None:
        if (text := account_problem(e)) is not None:
            raise PlayError(text) from e
        self._say("Real-Debrid pide un respiro…")
        await asyncio.sleep(BUSY_S)  # demasiadas peticiones: se vuelve a probar

    async def _known(self, h: str) -> object | None:
        """Uno que ya se sabe que funciona."""
        from app import main as core

        key = (h, self.ep, self.season)
        cached = core._resolved.get(key)
        try:
            if cached is None and config.RD_TOKEN and h not in self.r.via_tb:
                url = await self._try(h)
                core._resolved.set(key, url)
                return url
            url = cached or await core._resolve_any(self.app, h, self.ep, self.season)
        except RDBusy as e:
            await self._busy(e)
            return None
        except DebridError as e:
            self._failed(h, e)
            return None
        if not await link_works(self.client, url):
            core._resolved.pop(key)
            self.tried.add(h)
            self.why["enlace"] += 1
            return None
        core._resolved.set(key, url)
        return url

    async def _try(self, h: str) -> object:
        """Uno sin comprobar, en Real-Debrid. Si no vale, no deja rastro en la cuenta."""
        rd, created, ok = self.app.state.rd, [], False
        try:
            url = await rd.obtain(h, self.ep, self.season, TRY_S, created, fresh=False)
            ok = await link_works(self.client, url)
            if not ok:
                raise Unavailable("el enlace de Real-Debrid no abre")
            self.store.set(h, ProbeStatus.CACHED)
            return url
        except (Blocked, Dead, NotCached, Unavailable) as e:
            self.store.set(h, RESULT[type(e)], str(e))
            raise
        finally:
            if not ok:
                for tid in created:
                    await asyncio.shield(rd.delete(tid))

    def _mixed(self, order: list[tuple]) -> list[tuple]:
        """Una tanda: lo primero de tus preferencias y uno de los que más pinta tienen de ir,
        para no gastar un minuto entero si todo lo que prefieres está bloqueado."""
        batch = order[: PARALLEL - 1]
        rest = order[PARALLEL - 1 :]
        if rest:
            est = self.r.estimates
            batch.append(max(rest, key=lambda x: getattr(est.get(x[1].infohash), "p_cached", 0.0)))
        return batch

    async def _batch(self, batch: list[tuple], seconds: float) -> Found | None:
        """Varios a la vez; gana el primero en el orden de preferencia, no el más rápido."""
        from app import main as core

        end = time.monotonic() + seconds
        # Sin cancelar los que sobren: acaban solos en unos segundos, borran lo suyo de la
        # cuenta y lo averiguado queda guardado.
        tasks = [asyncio.create_task(self._try(it.infohash)) for _, it, _ in batch]
        for t in tasks:
            _loose.add(t)
            t.add_done_callback(_forget)
        for (rel, it, _), t in zip(batch, tasks, strict=True):
            await asyncio.wait({t}, timeout=max(0.0, end - time.monotonic()))
            if not t.done():
                self.tried.add(it.infohash)
                continue
            try:
                url = t.result()
            except RDBusy as e:
                await self._busy(e)
                continue
            except DebridError as e:
                self._failed(it.infohash, e)
                continue
            self.tried.add(it.infohash)
            self.r.statuses[it.infohash] = ProbeStatus.CACHED
            core._resolved.set((it.infohash, self.ep, self.season), url)
            return Found(rel, it, url)
        return None

    async def search(self, order_of: Callable[[bool], list[tuple]], ready: str | None) -> Found:
        """`order_of(último_recurso)`: candidatos en orden de preferencia, con lo que se sabe."""
        prober = self.app.state.prober
        prober.user_busy += 1  # el cupo de Real-Debrid, para lo que estás esperando
        t0 = time.monotonic()
        try:
            while self.alive():
                self._refresh()
                spent = time.monotonic() - t0
                if spent > MAX_S:
                    break
                order = [x for x in order_of(False) if x[1].infohash not in self.tried]
                order.sort(key=lambda x: x[1].infohash != ready)
                best = next((i for i, x in enumerate(order) if x[2]), None)
                if best is not None:
                    if best and spent < BETTER_S and len(self.tried) < BETTER_TRIES:
                        batch = order[: min(best, PARALLEL)]
                    else:
                        rel, it, _ = order[best]
                        self._say(f"Preparando {rel.group or 'torrent'} {rel.resolution or ''}p…")
                        self.st.release = it.title
                        if (url := await self._known(it.infohash)) is not None:
                            return Found(rel, it, url)
                        continue
                else:
                    if spent >= SEARCH_S or not config.RD_TOKEN:
                        break  # solo con TorBox ya se sabe: lo demás no está listo
                    order = order or [
                        x for x in order_of(True) if x[1].infohash not in self.tried
                    ]  # fmt: skip
                    if not order or self.rechecked:
                        order = self._second_chance(order_of)
                    batch = self._mixed(order)
                if not batch:
                    break
                n = len(self.tried)
                self._say(
                    f"Probando torrents en Real-Debrid… ({n + 1} de {n + len(order)})"
                    if n
                    else "Probando torrents en Real-Debrid…"
                )
                limiter = getattr(self.app.state.rd, "add_limiter", None)
                if limiter is not None and (wait := limiter.wait()) > 3 and best is None:
                    self._say(
                        f"Real-Debrid solo deja probar {config.RD_ADDMAGNET_PER_MIN} por minuto:"
                        f" sigo en {wait:.0f} s…"
                    )
                left = SEARCH_S if best is None else BETTER_S
                if (found := await self._batch(batch, max(1.0, left - spent))) is not None:
                    self.st.release = found.it.title
                    return found
        finally:
            prober.user_busy -= 1
        if not self.alive():
            raise PlayError("")  # has abierto otra cosa
        return await self._download_best(order_of)

    def summary(self) -> str:
        parts = [
            f"{self.why[k]} {one if self.why[k] == 1 else many}"
            for k, one, many in (
                ("blocked", "bloqueado", "bloqueados"),
                ("not_cached", "sin descargar", "sin descargar"),
                ("dead", "sin nadie que lo comparta", "sin nadie que los comparta"),
                ("unavailable", "caído", "caídos"),
                ("enlace", "que no abre", "que no abren"),
                ("error", "con error", "con error"),
            )
            if self.why[k]
        ]
        return ", ".join(parts)

    async def _download_best(self, order_of: Callable[[bool], list[tuple]]) -> Found:
        """Nada listo: se pone a descargar el que antes puede acabar."""
        status = self.r.statuses
        good = {x[1].infohash: i for i, x in enumerate(order_of(True, pending=True))}
        waiting = {ProbeStatus.NOT_CACHED} | (set() if config.RD_TOKEN else {None})
        cands = [
            (rel, it) for rel, it in self.r.ranked
            if it.infohash in good and status.get(it.infohash) in waiting
            and it.seeders >= MIN_SEEDERS and not rel.is_pack
        ]  # fmt: skip
        if not cands:
            tail = f" ({self.summary()})" if self.why else ""
            raise PlayError(
                f"Tu debrid no tiene listo ningún torrent de este episodio{tail}. Prueba más tarde"
            )
        # Muchos compartiéndolo = baja rápido; a partir de 30 ya manda la preferencia.
        rel, it = min(cands, key=lambda x: (-min(x[1].seeders, 30) // 10, good[x[1].infohash]))
        self.st.release = it.title
        return Found(rel, it, await self.download(it.infohash))

    async def download(self, h: str) -> object:
        """Espera a que el debrid lo descargue, enseñando el %. Si tarda, se queda bajando."""
        from app import main as core

        t0, pct = time.monotonic(), 0.0
        while self.alive():
            try:
                url = await core._resolve_any(self.app, h, self.ep, self.season, retry=True)
            except NotCached as e:
                pct = e.progress or 0.0
                spent = time.monotonic() - t0
                if spent > DOWNLOAD_S or (not pct and spent > STUCK_S):
                    raise PlayError(
                        "No estaba listo y tarda en descargarse"
                        + (f" (va por el {pct:.0f} %)" if pct else "")
                        + ". Se queda bajando en tu cuenta: prueba dentro de un rato"
                    ) from e
                self._say(f"No estaba listo: tu debrid lo está descargando… {pct:.0f} %")
                await asyncio.sleep(1)
                continue
            except Blocked as e:
                raise PlayError("Tu debrid bloquea este torrent. Elige otro") from e
            except Dead as e:
                raise PlayError("Este torrent ya no lo comparte nadie. Elige otro") from e
            except DebridError as e:
                raise PlayError(account_problem(e) or f"Tu debrid ha fallado: {e}") from e
            if not await link_works(self.client, url):
                raise PlayError("El enlace que da tu debrid no abre. Elige otro torrent")
            core._resolved.set((h, self.ep, self.season), url)
            return url
        raise PlayError("")
