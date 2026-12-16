"""Orden de los streams.

0. 🚫 BLOCKED y DEAD al final de todo (u ocultos con HIDE_UNPLAYABLE).
1. ⏳ NOT_CACHED y ⚠️ UNAVAILABLE detrás de lo demás (no se pueden reproducir ahora).
2. ❔ probablemente bloqueados (sin sondear, según el historial) por debajo de todos los demás.
3. Subs ES (explícito > multi > nada).
4. ⚡ CACHED antes que los no sondeados (un ⚡ confirmado gana a cualquier estimación).
5. Resolución (2160 > 1080 > 720 > resto); entre no sondeados, más probabilidad de ⚡ según
   el historial; episodio suelto antes que pack; seeders.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.history import Estimate
from app.parsing.release import Release
from app.probe_store import ProbeStatus
from app.sources.nyaa import NyaaItem

_RES_RANK = {2160: 3, 1080: 2, 720: 1}
HIDDEN = {ProbeStatus.BLOCKED, ProbeStatus.DEAD}
NOT_PLAYABLE_NOW = {ProbeStatus.NOT_CACHED, ProbeStatus.UNAVAILABLE}

Pair = tuple[Release, NyaaItem]


def sort_key(pair: Pair, status: ProbeStatus | None = None, est: Estimate | None = None) -> tuple:
    rel, item = pair
    if status is not None:
        est = None  # lo sondeado manda
    return (
        status in HIDDEN,
        status in NOT_PLAYABLE_NOW,
        bool(est and est.likely_blocked),
        -int(rel.subs_es),
        status != ProbeStatus.CACHED,
        -_RES_RANK.get(rel.resolution or 0, 0),
        -(est.p_cached if est else 0.0),
        rel.is_pack,
        -item.seeders,
    )


def rank(
    pairs: list[Pair],
    statuses: Mapping[str, ProbeStatus] | None = None,
    estimates: Mapping[str, Estimate] | None = None,
    hide_unplayable: bool = True,
) -> list[Pair]:
    """`hide_unplayable=False`: BLOCKED/DEAD al final de todo (🚫) en vez de ocultarlos."""
    statuses = statuses or {}
    estimates = estimates or {}
    visible = [p for p in pairs if not hide_unplayable or statuses.get(p[1].infohash) not in HIDDEN]
    return sorted(
        visible,
        key=lambda p: sort_key(p, statuses.get(p[1].infohash), estimates.get(p[1].infohash)),
    )
