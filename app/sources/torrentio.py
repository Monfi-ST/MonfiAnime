"""Torrentio (torrentio.strem.fun, el addon de Stremio): su API pública devuelve los torrents
de muchos trackers (Nyaa, EZTV, 1337x, TPB, trackers en español…) ya filtrados por id de
Kitsu y episodio. Cubre lo que no está en Nyaa ni en nekoBT: releases "scene" (SUGOI,
MeGusta, el VARYG con "WEB.DL") que Real-Debrid no bloquea por el nombre.

Medido (Fool Night ep 1, dic 2026): 54 torrents frente a 15 de Nyaa + nekoBT, y los de Nyaa
daban error 35 en RD. Sin clave ni debrid configurado (no se le manda ningún token). Cada
resultado: `infoHash`, `title` = nombre del torrent [\\n fichero del episodio si es pack]
\\n "👤 seeders 💾 tamaño ⚙️ tracker" [\\n idiomas con banderas]. Límites no publicados:
una petición por episodio, caché de 15 min y, ante un 429 o un fallo, se sigue sin él.
"""

from __future__ import annotations

import logging
import re
import time

import httpx

from app import config
from app.cache import TTLCache
from app.sources.nyaa import NyaaItem

log = logging.getLogger("monfianime.torrentio")
_cache = TTLCache(ttl=15 * 60)
paused_until = 0.0

_INFO = re.compile(r"👤\s*(\d+)|💾\s*([\d.]+)\s*([KMGT]i?B)|⚙️\s*(.+?)\s*$")
_UNITS = {"KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30, "TB": 1 << 40}


def to_item(s: dict) -> NyaaItem | None:
    h = (s.get("infoHash") or "").lower()
    lines = [x.strip() for x in (s.get("title") or "").split("\n") if x.strip()]
    if len(h) != 40 or not lines:
        return None
    seeders, size, tracker = 0, 0, ""
    for line in lines[1:]:
        if "👤" not in line and "💾" not in line:
            continue
        for m in _INFO.finditer(line):
            if m.group(1):
                seeders = int(m.group(1))
            elif m.group(2):
                size = int(float(m.group(2)) * _UNITS.get(m.group(3).replace("i", ""), 1))
            elif m.group(4):
                tracker = m.group(4)
        break
    return NyaaItem(title=lines[0], infohash=h, size=size, seeders=seeders, leechers=0,
                    category=tracker, url="", trusted=False, source="torrentio")  # fmt: skip


async def search(client: httpx.AsyncClient, kitsu_id: str, ep: int | None) -> list[NyaaItem]:
    """Torrents de ese episodio (o de la película si `ep` es None)."""
    global paused_until
    if not config.TORRENTIO or time.monotonic() < paused_until:
        return []
    sid = f"movie/kitsu:{kitsu_id}" if ep is None else f"series/kitsu:{kitsu_id}:{ep}"
    url = f"{config.TORRENTIO_URL}/stream/{sid}.json"
    if (hit := _cache.get(url)) is not None:
        return hit
    try:
        r = await client.get(url, headers={"User-Agent": config.USER_AGENT}, timeout=10)
        if r.status_code == 429:
            paused_until = time.monotonic() + 120
            log.warning("Torrentio: 429, pausa de 2 min")
            return []
        r.raise_for_status()
        streams = r.json().get("streams") or []
    except (httpx.HTTPError, ValueError) as e:
        log.info("Torrentio no disponible: %s", e)
        return []
    items = [it for s in streams if (it := to_item(s)) is not None]
    _cache.set(url, items)
    return items
