"""nekoBT (nekobt.to): tracker de anime con API JSON abierta. Además de lo que también está
en Nyaa trae releases propios, y cada torrent lleva los idiomas de audio y subtítulos
sacados del mediainfo (`audio_lang`, `sub_lang`: "ja,en,es-es,es-419"…).

Su búsqueda interpreta "Título 05" a su manera (medido: "Sousou no Frieren 05" solo trae la
S2, "Edgerunners S02E01" no trae los packs, "Edgerunners II" no trae nada), así que por cada
título base (sin "II"/"2nd Season") se pide el título solo (todo lo de la serie, hasta 200)
y además "título NN" (para series largas, donde lo del ep no entra en esos 200). El filtro
de episodio y temporada es el mismo que para Nyaa. Límites no publicados: pocas consultas,
caché de 15 min y, ante un 429 o un fallo, se sigue solo con Nyaa.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from app import config
from app.cache import TTLCache
from app.sources.nyaa import NyaaItem, _base, _unique

log = logging.getLogger("monfianime.nekobt")
API = "https://nekobt.to/api/v1/torrents/search"
LIMIT = 100
MAX_PAGES = 2
DOWN_S = 300.0  # caído: no se le vuelve a preguntar en este tiempo
_cache = TTLCache(ttl=15 * 60)
paused_until = 0.0


def _langs(v: str | None) -> tuple[str, ...]:
    return tuple(x.strip().lower() for x in (v or "").split(",") if x.strip())


def to_item(r: dict) -> NyaaItem | None:
    h = (r.get("infohash") or "").lower()
    if len(h) != 40 or r.get("deleted") or r.get("hidden"):
        return None
    return NyaaItem(
        title=r.get("title") or "",
        infohash=h,
        size=int(r.get("filesize") or 0),
        seeders=int(r.get("seeders") or 0),
        leechers=int(r.get("leechers") or 0),
        category="neko",
        url=f"https://nekobt.to/torrents/{r.get('id')}",
        trusted=False,
        audio=_langs(r.get("audio_lang")),
        subs=_langs(r.get("sub_lang")),
        source="nekobt",
    )


def build_queries(titles: list[str], ep: int | None) -> list[tuple[str, int]]:
    """(consulta, páginas)."""
    out: list[tuple[str, int]] = []
    for base in _unique([_base(t) for t in titles])[:2]:
        out.append((base, MAX_PAGES))
        if ep is not None:
            out.append((f"{base} {ep:02d}", 1))
    return out


async def _query(client: httpx.AsyncClient, q: str, pages: int) -> list[NyaaItem]:
    global paused_until
    if (hit := _cache.get(q)) is not None:
        return hit
    if time.monotonic() < paused_until:
        return []
    items: list[NyaaItem] = []
    for page in range(pages):
        r = await client.get(
            API,
            params={"query": q, "limit": LIMIT, "offset": page * LIMIT},
            headers={"User-Agent": config.USER_AGENT},
            timeout=10,
        )
        if r.status_code == 429:
            paused_until = time.monotonic() + 120
            log.warning("nekoBT responde 429: pausa de 2 min")
            break
        r.raise_for_status()
        data = r.json().get("data") or {}
        items += [it for x in data.get("results") or [] if (it := to_item(x))]
        if not data.get("more"):
            break
    _cache.set(q, items)
    log.info("nekoBT '%s' → %d", q, len(items))
    return items


async def search(client: httpx.AsyncClient, titles: list[str], ep: int | None) -> list[NyaaItem]:
    global paused_until
    if not config.NEKOBT:
        return []
    results = await asyncio.gather(
        *(_query(client, q, p) for q, p in build_queries(titles, ep)), return_exceptions=True
    )
    seen: dict[str, NyaaItem] = {}
    for res in results:
        if isinstance(res, BaseException):
            if time.monotonic() >= paused_until:  # un solo aviso
                paused_until = time.monotonic() + DOWN_S
                status = getattr(getattr(res, "response", None), "status_code", "")
                log.warning(
                    "nekoBT no responde (%s %s): pausa de 5 min", type(res).__name__, status
                )
            continue
        for it in res:
            seen.setdefault(it.infohash, it)
    return list(seen.values())
