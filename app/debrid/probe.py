"""Sondeo de torrents en Real-Debrid y cola en segundo plano."""

from __future__ import annotations

import asyncio
import itertools
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

from app.debrid.ratelimit import RateLimiter
from app.debrid.realdebrid import (
    Blocked,
    Dead,
    NotCached,
    RDBusy,
    RDError,
    RealDebrid,
    Unavailable,
)
from app.probe_store import ProbeStatus, ProbeStore

log = logging.getLogger(__name__)

Inspect = Callable[[str, str], Awaitable[None]]  # (infohash, enlace directo)

# Los cacheados pasan a "downloaded" en ~3 s (p90 4,2, medido); lo que no, no lo está ni a los 8.
PROBE_TIMEOUT = 5.0


async def probe(
    rd: RealDebrid,
    infohash: str,
    ep: int | None,
    season: int | None,
    inspect: Inspect | None = None,
) -> tuple[ProbeStatus, str]:
    """Clasifica un torrent llegando hasta unrestrict del fichero del episodio (el error 35
    puede saltar por nombre de fichero). Borra de RD lo que haya añadido. Si está en caché,
    `inspect(infohash, enlace)` mira sus pistas antes de borrarlo (sus fallos no cuentan).
    RDBusy y otros RDError se propagan."""
    created: list[str] = []
    try:
        link = await rd.obtain(infohash, ep, season, PROBE_TIMEOUT, created, fresh=False)
        if inspect is not None:
            try:
                await inspect(infohash, link)
            except Exception as e:  # noqa: BLE001 - la verificación de pistas es opcional
                log.info("Pistas de %s: no se pudieron leer: %s", infohash[:8], e)
        return ProbeStatus.CACHED, ""
    except NotCached as e:
        return ProbeStatus.NOT_CACHED, str(e)
    except Blocked as e:
        return ProbeStatus.BLOCKED, str(e)
    except Dead as e:
        return ProbeStatus.DEAD, str(e)
    except Unavailable as e:
        return ProbeStatus.UNAVAILABLE, str(e)
    finally:
        for tid in created:
            await rd.delete(tid)


@dataclass
class Campaign:
    """Sondeo adaptativo de un episodio: candidatos en orden de ranking; se para al llegar a
    `target` ⚡ (contando los ya conocidos) o tras `max_probes` sondeos nuevos. Los de `must`
    (subs ES explícitos) se sondean aunque el objetivo ya esté cumplido."""

    key: str
    infohashes: list[str]
    ep: int | None
    season: int | None
    cached: int = 0
    probed: int = 0
    must: frozenset[str] = frozenset()
    priority: int = 0
    seq: int = 0


class Prober:
    """Campañas de sondeo. Con un worker (por defecto) se ejecutan de una en una: primero la
    del último episodio abierto (`current`), luego por prioridad (abierto > prefetch) y orden
    de llegada. Entre sondeo y sondeo, la campaña en curso cede el turno si hay una pendiente
    mejor (vuelve a la cola con lo que le queda). Al abrir un episodio, las campañas fuera de
    la ventana de foco (otro anime u otros episodios) se cancelan (`set_focus`) para no gastar
    el cupo de addMagnet. Ante 21/34/36 pausa todos los sondeos y reintenta el mismo torrent."""

    PRIORITY_CURRENT = 0
    PRIORITY_PREFETCH = 1

    def __init__(
        self,
        rd: RealDebrid,
        store: ProbeStore,
        concurrency: int = 1,
        target_cached: int = 5,
        max_probes: int = 40,
        inspect: Inspect | None = None,
        pace: RateLimiter | None = None,
    ) -> None:
        self.rd = rd
        self.inspect = inspect
        self.pace = pace  # deja parte del cupo de addMagnet para lo que se está esperando
        self.store = store
        self.concurrency = concurrency
        self.target_cached = target_cached
        self.max_probes = max_probes
        self.pending: list[Campaign] = []
        self.running: set[str] = set()
        self._seq = itertools.count()
        self._wake = asyncio.Event()
        self._idle = asyncio.Event()
        self._idle.set()
        self.focus: set[str] = set()  # vacío = sin restricción
        self.current: str | None = None  # último episodio abierto: su campaña va primero
        self.in_flight: set[str] = set()  # infohashes sondeándose ahora mismo
        self.paused_until = 0.0
        self.user_busy = 0  # /resolve en curso: tienen prioridad sobre los sondeos
        self._workers: list[asyncio.Task] = []

    @property
    def active(self) -> set[str]:
        """Claves de campañas encoladas o en curso."""
        return {c.key for c in self.pending} | self.running

    def set_focus(self, keys: set[str], current: str | None = None) -> None:
        """Solo siguen vivas las campañas con estas claves; el resto se cancela. `current`
        (el episodio que se acaba de abrir) pasa delante de las demás."""
        dropped = self.active - keys
        if dropped:
            log.info("Campañas canceladas por cambio de episodio: %s", ", ".join(sorted(dropped)))
        self.focus = set(keys)
        self.current = current
        self.pending = [c for c in self.pending if c.key in self.focus]
        self._check_idle()

    def _rank(self, c: Campaign) -> tuple:
        return (c.key != self.current, c.priority, c.seq)

    def _should_yield(self, c: Campaign) -> Campaign | None:
        better = [p for p in self.pending if not self._cancelled(p)]
        best = min(better, key=self._rank, default=None)
        return best if best is not None and self._rank(best) < self._rank(c) else None

    def _check_idle(self) -> None:
        if not self.pending and not self.running:
            self._idle.set()

    async def join(self) -> None:
        """Espera a que no quede ninguna campaña encolada ni en curso."""
        await self._idle.wait()

    def _cancelled(self, c: Campaign) -> bool:
        return bool(self.focus) and c.key not in self.focus

    def enqueue_campaign(
        self,
        key: str,
        ranked: list[str],
        statuses: Mapping[str, ProbeStatus],
        ep: int | None,
        season: int | None,
        priority: int = PRIORITY_CURRENT,
        must: frozenset[str] = frozenset(),
    ) -> bool:
        """`ranked`: infohashes en orden de ranking; `statuses`: lo ya conocido (incluida la
        cuenta); `must`: se sondean aunque se cumpla el objetivo (subs ES). Devuelve False si
        no hace falta (objetivo cumplido sin `must` pendientes, nada que sondear, campaña
        igual ya activa o fuera del foco actual)."""
        if key in self.active or (self.focus and key not in self.focus):
            return False
        cached = sum(1 for h in ranked if statuses.get(h) == ProbeStatus.CACHED)
        todo = [h for h in ranked if h not in statuses]
        if cached >= self.target_cached:
            todo = [h for h in todo if h in must]
        if not todo:
            return False
        campaign = Campaign(
            key, todo, ep, season, cached=cached, must=must, priority=priority, seq=next(self._seq)
        )
        self.pending.append(campaign)
        self._idle.clear()
        self._wake.set()
        return True

    @property
    def size(self) -> int:
        return len(self.active)

    def start(self) -> None:
        self._workers = [asyncio.create_task(self._worker()) for _ in range(self.concurrency)]

    async def stop(self) -> None:
        for w in self._workers:
            w.cancel()
        await asyncio.gather(*self._workers, return_exceptions=True)

    async def _wait_pause(self) -> None:
        """Un tramo de espera (pausa por RD o /resolve en curso); el llamante vuelve a mirar."""
        if (wait := self.paused_until - time.monotonic()) > 0:
            await asyncio.sleep(min(wait, 1.0))  # despierta a menudo por si la cancelan
        elif self.user_busy:
            await asyncio.sleep(0.2)

    async def probe_one(
        self, infohash: str, ep: int | None, season: int | None, c: Campaign | None = None
    ) -> ProbeStatus | None:
        """Sondea y guarda; si RD está ocupado, pausa y reintenta.
        None = error inesperado o campaña cancelada mientras esperaba."""
        if self.pace is not None:
            await self.pace.acquire()
        while True:
            if c is not None and self._cancelled(c):
                return None
            if self.paused_until > time.monotonic() or self.user_busy:
                await self._wait_pause()
                continue
            try:
                status, detail = await probe(self.rd, infohash, ep, season, self.inspect)
            except RDBusy as e:
                self.paused_until = max(self.paused_until, time.monotonic() + e.retry_after)
                log.warning("RD ocupado (%s): pauso sondeos %.0f s", e.code, e.retry_after)
                continue
            except RDError as e:
                log.warning("Sondeo %s falló: %s", infohash, e)
                return None
            self.store.set(infohash, status, detail)
            log.info("Sondeo %s ep=%s → %s", infohash[:8], ep, status.value)
            return status

    async def run_campaign(self, c: Campaign) -> bool:
        """Devuelve True si cede el turno (lo pendiente queda en `c.infohashes`)."""
        for i, h in enumerate(c.infohashes):
            if self._cancelled(c):
                log.info("Campaña %s cancelada tras %d sondeos", c.key, c.probed)
                return False
            if (better := self._should_yield(c)) is not None:
                log.info("Campaña %s cede el turno a %s", c.key, better.key)
                c.infohashes = c.infohashes[i:]
                return True
            if c.probed >= self.max_probes:
                break
            if c.cached >= self.target_cached and h not in c.must:
                continue
            if h in self.in_flight:
                continue  # lo está sondeando otra campaña
            if (known := self.store.get(h)) is not None:  # sondeado mientras tanto
                c.cached += known == ProbeStatus.CACHED
                continue
            self.in_flight.add(h)
            try:
                status = await self.probe_one(h, c.ep, c.season, c)
            finally:
                self.in_flight.discard(h)
            if status is None and self._cancelled(c):
                continue  # el bucle lo detecta y sale
            c.probed += 1
            c.cached += status == ProbeStatus.CACHED
        log.info(
            "Campaña %s: %d ⚡ (objetivo %d), %d sondeos (máx %d)",
            c.key, c.cached, self.target_cached, c.probed, self.max_probes,
        )  # fmt: skip
        return False

    async def _take(self) -> Campaign:
        while True:
            self.pending = [c for c in self.pending if not self._cancelled(c)]
            if self.pending:
                best = min(self.pending, key=self._rank)
                self.pending.remove(best)
                return best
            self._check_idle()
            self._wake.clear()
            await self._wake.wait()

    async def _worker(self) -> None:
        while True:
            c = await self._take()
            self.running.add(c.key)
            yielded = False
            try:
                yielded = await self.run_campaign(c)
            except Exception:
                log.exception("Error inesperado en la campaña %s", c.key)
            finally:
                self.running.discard(c.key)
                if yielded:
                    self.pending.append(c)
                self._check_idle()
