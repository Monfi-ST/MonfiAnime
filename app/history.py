"""¿Pasará el filtro de RD un torrent sin sondear? Estimación con el historial de sondeos.

Cadena de tasas suavizadas (cada nivel se encoge hacia el anterior con peso K): global →
grupo+fuente en todos los animes (grupo solo si hay pocas muestras) → este anime → este
anime y este grupo+fuente. El anime manda: RD bloquea por título, y en un anime bloqueado
caen todos los grupos (caso real kitsu 50040: Judas, DKB, ToonsHub, Erai-raws, VARYG).
Antes de todo eso manda la etiqueta WEB-DL/WEBRip del nombre (`WEB_TAGS`).
Nada se oculta ni se filtra: solo cambia el orden y la marca ❔.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from app.parsing.release import Release
from app.probe_store import ProbeStatus

K = 3.0
MIN_SAMPLES = 5
LIKELY_BLOCKED = 0.8  # ❔ por encima de esta probabilidad de bloqueo
HOSTILE_RATE = 0.9  # anime "hostil": sondear primero lo menos típico
HOSTILE_MIN = 10
PRIOR_BLOCK = 0.5
PRIOR_CACHED = 0.2
# Lo que más pesa en el filtro de RD es que el nombre lleve "WEB-DL" o "WEBRip". Medido el
# 24/12/2026 con 269 sondeos: 65 de 68 bloqueados y 2 listos; sin esa etiqueta, 82 de 201 y 54.
WEB_TAGS = {"WEB-DL", "WEBRip"}
WEB_BLOCK, WEB_CACHED = 0.95, 0.03
_BAD = {ProbeStatus.BLOCKED, ProbeStatus.DEAD}
RAW = re.compile(r"(?<!erai-)raws?\b", re.IGNORECASE)  # AsukaRaws, Ohys-Raws; Erai-raws subtitula


@dataclass
class Counts:
    n: int = 0
    bad: int = 0
    cached: int = 0

    def add(self, status: ProbeStatus) -> None:
        self.n += 1
        self.bad += status in _BAD
        self.cached += status == ProbeStatus.CACHED

    @property
    def rate(self) -> float:
        return self.bad / self.n if self.n else 0.0


@dataclass(frozen=True)
class Estimate:
    p_block: float
    p_cached: float
    likely_blocked: bool
    why: str  # "este anime 44/47 · ToonsHub WEB-DL 9/10"


def _shrink(hits: int, n: int, prior: float) -> float:
    return (hits + K * prior) / (n + K)


def _group(rel: Release) -> str | None:
    return rel.group.lower() if rel.group else None


class History:
    def __init__(
        self,
        rows: Iterable[tuple[str, str, str | None, str | None, ProbeStatus]],
        anime: str,
    ) -> None:
        self.anime = anime
        self.all = Counts()
        self.here = Counts()
        self.by_web = Counts()
        self.by_gs: dict[tuple[str, str | None], Counts] = defaultdict(Counts)
        self.by_g: dict[str, Counts] = defaultdict(Counts)
        self.here_gs: dict[tuple[str, str | None], Counts] = defaultdict(Counts)
        self.here_g: dict[str, Counts] = defaultdict(Counts)
        self.here_src: dict[str | None, Counts] = defaultdict(Counts)
        for _, a, g, src, status in rows:
            g = g.lower() if g else None
            here = a == anime
            self.all.add(status)
            if src in WEB_TAGS:
                self.by_web.add(status)
            if here:
                self.here.add(status)
                self.here_src[src].add(status)
            if g:
                self.by_gs[(g, src)].add(status)
                self.by_g[g].add(status)
                if here:
                    self.here_gs[(g, src)].add(status)
                    self.here_g[g].add(status)

    @property
    def hostile(self) -> bool:
        """RD bloquea casi todo lo de este anime: conviene probar lo menos típico primero."""
        return self.here.n >= HOSTILE_MIN and self.here.rate > HOSTILE_RATE

    def _cell(
        self, by_gs: dict, by_g: dict, rel: Release, min_samples: int
    ) -> tuple[Counts, str] | None:
        if (g := _group(rel)) is None:
            return None
        gs = by_gs.get((g, rel.source))
        if gs is not None and gs.n >= min_samples:
            return gs, f"{rel.group} {rel.source or 'sin fuente'}"
        gg = by_g.get(g)
        return (gg, rel.group or "") if gg is not None and gg.n else None

    def estimate(self, rel: Release) -> Estimate:
        p_block = _shrink(self.all.bad, self.all.n, PRIOR_BLOCK)
        p_cached = _shrink(self.all.cached, self.all.n, PRIOR_CACHED)
        why: list[str] = []
        evidence = 0
        web = rel.source in WEB_TAGS
        if web:  # vale también recién instalada, sin historial
            p_block = _shrink(self.by_web.bad, self.by_web.n, WEB_BLOCK)
            p_cached = _shrink(self.by_web.cached, self.by_web.n, WEB_CACHED)
            evidence = MIN_SAMPLES
        if (cell := self._cell(self.by_gs, self.by_g, rel, MIN_SAMPLES)) is not None:
            c, label = cell
            p_block = _shrink(c.bad, c.n, p_block)
            p_cached = _shrink(c.cached, c.n, p_cached)
            evidence = max(evidence, c.n)
            why.append(f"{label} {c.bad}/{c.n}")
        if self.here.n:
            p_block = _shrink(self.here.bad, self.here.n, p_block)
            p_cached = _shrink(self.here.cached, self.here.n, p_cached)
            evidence = max(evidence, self.here.n)
            why.insert(0, f"este anime {self.here.bad}/{self.here.n}")
        if (cell := self._cell(self.here_gs, self.here_g, rel, 1)) is not None:
            c, _ = cell
            p_block = _shrink(c.bad, c.n, p_block)
            p_cached = _shrink(c.cached, c.n, p_cached)
        if web and not why:
            why.append(f"Real-Debrid suele bloquear los {rel.source}")
        likely = p_block > LIKELY_BLOCKED and evidence >= MIN_SAMPLES
        return Estimate(p_block, p_cached, likely, " · ".join(why))

    def atypical_key(self, rel: Release) -> tuple:
        """Orden de sondeo en un anime hostil: grupos y fuentes que aún no han fallado aquí,
        raws y resoluciones bajas primero (son los que más pueden pasar el filtro por nombre)."""
        g = _group(rel)
        grp = self.here_g.get(g) if g else None
        src = self.here_src.get(rel.source)
        raw = bool(RAW.search(rel.group or "") or RAW.search(rel.raw))
        return (
            round(grp.rate, 1) if grp else 0.0,
            round(src.rate, 1) if src else 0.0,
            not raw,
            rel.resolution or 0,
        )
