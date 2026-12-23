"""Búsqueda en Nyaa vía RSS.

El RSS devuelve como máximo 75 resultados e ignora paginación/orden. Nyaa (ddos-guard)
atiende en serie las peticiones de una IP y responde 429 a ráfagas, así que se usan
pocas consultas agrupadas con OR que solo se dividen si llegan al tope.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from app import config
from app.cache import TTLCache

log = logging.getLogger(__name__)

RSS_URL = "https://nyaa.si/"
NS = {"nyaa": "https://nyaa.si/xmlns/nyaa"}
_UNITS = {"B": 1, "KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "TiB": 1024**4}
RSS_CAP = 75
RETRY_DELAYS = (0.5, 1.0)  # reintentos ante 429
HTML_PAGE_SIZE = 75

_cache = TTLCache(ttl=15 * 60)
_stale: dict = {}  # último resultado bueno de cada búsqueda (si Nyaa falla o nos pausa)
_STALE_MAX = 4000
_sems: dict = {}


def _sem() -> asyncio.Semaphore:
    """Semáforo por bucle de eventos (uno global se ata al primer bucle que lo usa)."""
    loop = asyncio.get_running_loop()
    if (sem := _sems.get(loop)) is None:
        _sems.clear()
        sem = _sems[loop] = asyncio.Semaphore(3)
    return sem


def reset() -> None:
    """Olvida cachés y pausas (tests)."""
    global paused_until, _last_request
    _cache._data.clear()
    _stale.clear()
    paused_until = _last_request = 0.0


_last_request = 0.0
paused_until = 0.0  # monotonic: hasta aquí no se pregunta a Nyaa (tras un 429)


def pause_left() -> float:
    return max(0.0, paused_until - time.monotonic())


def _remember(key: tuple, items: list) -> None:
    if len(_stale) >= _STALE_MAX:
        _stale.pop(next(iter(_stale)))
    _stale[key] = items


def _pause(retry_after: str | None) -> None:
    global paused_until
    try:
        wait = max(float(retry_after or 0), config.NYAA_PAUSE_S)
    except ValueError:
        wait = config.NYAA_PAUSE_S
    paused_until = time.monotonic() + wait
    log.warning("Nyaa responde 429: pausa de %.0f s (solo caché mientras tanto)", wait)


@dataclass(frozen=True)
class NyaaItem:
    title: str
    infohash: str
    size: int
    seeders: int
    leechers: int
    category: str
    url: str
    trusted: bool
    # Idiomas comprobados por la fuente (nekoBT los saca del mediainfo): códigos como
    # "ja", "en", "es-es", "es-419". Vacío = no se sabe.
    audio: tuple[str, ...] = ()
    subs: tuple[str, ...] = ()
    source: str = "nyaa"

    @property
    def audio_es(self) -> bool:
        return any(a.startswith("es") for a in self.audio)


def _size(text: str) -> int:
    m = re.match(r"([\d.]+)\s*(\w+)", text or "")
    if not m:
        return 0
    return int(float(m.group(1)) * _UNITS.get(m.group(2), 1))


def parse_rss(xml: str) -> list[NyaaItem]:
    root = ET.fromstring(xml)
    items = []
    for it in root.iter("item"):

        def tag(name: str, el: ET.Element = it) -> str:
            return (el.findtext(f"nyaa:{name}", default="", namespaces=NS) or "").strip()

        infohash = tag("infoHash").lower()
        if not infohash:
            continue
        items.append(
            NyaaItem(
                title=(it.findtext("title") or "").strip(),
                infohash=infohash,
                size=_size(tag("size")),
                seeders=int(tag("seeders") or 0),
                leechers=int(tag("leechers") or 0),
                category=tag("categoryId"),
                url=(it.findtext("guid") or "").strip(),
                trusted=tag("trusted") == "Yes",
            )
        )
    return items


_ROW = re.compile(r'<tr class="(default|success|danger)">(.*?)</tr>', re.S)
_ROW_CAT = re.compile(r'href="/\?c=(\d_\d)"')
_ROW_TITLE = re.compile(r'<a href="/view/(\d+)" title="([^"]*)"')
_ROW_HASH = re.compile(r"urn:btih:([0-9a-fA-F]{40})")
_ROW_CELLS = re.compile(r'<td class="text-center"[^>]*>([^<]*)</td>')


def parse_html(page: str) -> list[NyaaItem]:
    """Filas de una página de resultados HTML de Nyaa."""
    items = []
    for cls, row in _ROW.findall(page):
        title, ih, cat = _ROW_TITLE.search(row), _ROW_HASH.search(row), _ROW_CAT.search(row)
        cells = [c.strip() for c in _ROW_CELLS.findall(row)]
        if not (title and ih) or len(cells) < 5:
            continue
        items.append(
            NyaaItem(
                title=html.unescape(title.group(2)).strip(),
                infohash=ih.group(1).lower(),
                size=_size(cells[0]),
                seeders=int(cells[-3] or 0),
                leechers=int(cells[-2] or 0),
                category=cat.group(1) if cat else "",
                url=f"https://nyaa.si/view/{title.group(1)}",
                trusted=cls == "success",
            )
        )
    return items


async def _fetch(
    client: httpx.AsyncClient, params: dict, parse: Callable[[str], list[NyaaItem]], what: str
) -> list[NyaaItem] | None:
    """GET a Nyaa con reintentos ante 429. None si falla (no se cachea). Peticiones
    espaciadas; si Nyaa insiste con 429, pausa global y no se le pregunta más."""
    global _last_request
    async with _sem():
        for attempt in range(len(RETRY_DELAYS) + 1):
            if pause_left():
                return None
            # Turno reservado sin await de por medio (sin locks atados a un bucle).
            now = time.monotonic()
            slot = max(now, _last_request + config.NYAA_MIN_INTERVAL)
            _last_request = slot
            if slot > now:
                await asyncio.sleep(slot - now)
            try:
                r = await client.get(RSS_URL, params=params)
                if r.status_code == 429:
                    if attempt < len(RETRY_DELAYS):
                        await asyncio.sleep(RETRY_DELAYS[attempt])
                        continue
                    _pause(r.headers.get("Retry-After"))
                    return None
                r.raise_for_status()
                return parse(r.text)
            except (httpx.HTTPError, ET.ParseError) as e:
                log.warning("Nyaa falló para %s: %s", what, e)
                return None
    return None


async def search(client: httpx.AsyncClient, query: str, category: str = "1_0") -> list[NyaaItem]:
    key = (query.lower(), category)
    if (hit := _cache.get(key)) is not None:
        return hit
    params = {"page": "rss", "q": query, "c": category, "f": "0"}
    items = await _fetch(client, params, parse_rss, repr(query))
    if items is None:
        stale = _stale.get(key)
        if stale is not None:
            log.info("Nyaa %r: sin respuesta; uso el último resultado (%d)", query, len(stale))
        return stale or []
    _cache.set(key, items)
    _remember(key, items)
    log.info("Nyaa %r → %d", query, len(items))
    return items


async def search_page(
    client: httpx.AsyncClient, query: str, page: int, category: str = "1_0"
) -> list[NyaaItem] | None:
    """Página `page` (1-based) de la búsqueda HTML. None si falla."""
    key = (query.lower(), category, page)
    if (hit := _cache.get(key)) is not None:
        return hit
    params = {"q": query, "c": category, "f": "0", "p": str(page)}
    items = await _fetch(client, params, parse_html, f"{query!r} p{page}")
    if items is None:
        return _stale.get(key)
    _cache.set(key, items)
    _remember(key, items)
    return items


async def _fetch_pages(client: httpx.AsyncClient, query: str, acc: list[NyaaItem]) -> None:
    """Páginas 2.. de la búsqueda HTML (la 1 coincide con el RSS) hasta agotar o el límite."""
    for page in range(2, config.NYAA_MAX_PAGES + 1):
        items = await search_page(client, query, page)
        if items is None:
            return
        acc.extend(items)
        if len(items) < HTML_PAGE_SIZE:
            break
    log.info("Nyaa %r: %d resultados extra por HTML", query, len(acc))


_paging: dict[str, tuple[asyncio.Task, list[NyaaItem]]] = {}


async def paginate(client: httpx.AsyncClient, query: str, budget: float | None) -> list[NyaaItem]:
    """Completa con la búsqueda HTML paginada. Espera como mucho `budget` segundos (None =
    hasta el final); lo que falte sigue en segundo plano y queda en caché."""
    key = query.lower()
    entry = _paging.get(key)
    if entry is None or entry[0].done():
        acc: list[NyaaItem] = []
        task = asyncio.create_task(_fetch_pages(client, query, acc))
        task.add_done_callback(lambda _t: _paging.pop(key, None))
        _paging[key] = entry = (task, acc)
    task, acc = entry
    try:
        await asyncio.wait_for(asyncio.shield(task), budget)
    except TimeoutError:
        log.info("Nyaa %r: paginación sigue en segundo plano (%d extra)", query, len(acc))
    return list(acc)


@dataclass(frozen=True)
class Query:
    """Consulta a Nyaa. Si llega al tope del RSS, se sustituye por `parts` (más específicas);
    si no tiene `parts`, se completa con la búsqueda HTML paginada."""

    text: str
    parts: tuple[Query, ...] = ()


async def _run(client: httpx.AsyncClient, q: Query, deadline: float | None) -> list[NyaaItem]:
    items = await search(client, q.text)
    if len(items) < RSS_CAP:
        return items
    if q.parts:
        nested = await asyncio.gather(*(_run(client, p, deadline) for p in q.parts))
        return items + [it for sub in nested for it in sub]
    budget = None if deadline is None else max(0.0, deadline - time.monotonic())
    return items + await paginate(client, q.text, budget)


async def search_many(
    client: httpx.AsyncClient, queries: list[Query], budget: float | None = None
) -> list[NyaaItem]:
    """`budget`: segundos máximos para la paginación HTML (None = sin límite)."""
    deadline = None if budget is None else time.monotonic() + budget
    results = await asyncio.gather(*(_run(client, q, deadline) for q in queries))
    seen: dict[str, NyaaItem] = {}
    for items in results:
        for it in items:
            seen.setdefault(it.infohash, it)
    return list(seen.values())


_SEASON_MARK = re.compile(
    r"(?i:\b\d{1,2}(?:st|nd|rd|th)\s+Season\b|\bSeason\s*\d{1,2}\b|\bS\d{1,2}\b)"
    r"|\s(?:II|III|IV|VI|VII|VIII|IX)(?=\s*(?::|$))"
)


def clean_query(title: str) -> str:
    """Nyaa trata '-' como NOT y las palabras con apóstrofe no casan entre variantes:
    se eliminan esas palabras y la puntuación (incluidos '|' y paréntesis)."""
    words = [w for w in title.split() if not re.search(r"['’`]", w)]
    s = re.sub(r"[^\w\s]", " ", " ".join(words))
    return re.sub(r"\s+", " ", s).strip()


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if x and not (x.lower() in seen or seen.add(x.lower()))]


def _any_of(terms: list[str]) -> str:
    return terms[0] if len(terms) == 1 else "|".join(f"({t})" for t in terms)


def build_queries(titles: list[str], ep: int | None, season: int | None) -> list[Query]:
    """Pocas consultas con OR (Nyaa sirve en serie ~0,45 s/consulta por IP).
    Por cada título: `(base) (05|S02E05)`; si llega al tope se divide en las consultas
    simples. Más una consulta de solo títulos para packs/batches/películas."""
    fulls = _unique([clean_query(t) for t in titles])
    queries: list[Query] = []
    if ep is not None:
        num = f"{ep:02d}"
        sxe = f"S{(season or 1):02d}E{num}"
        by_base: dict[str, list[str]] = {}
        for t in titles:
            base = _base(t)
            by_base.setdefault(base.lower(), [base]).append(clean_query(t))
        for base, *variants in by_base.values():
            narrower = tuple(
                Query(f"{v} {num}") for v in _unique(variants) if v.lower() != base.lower()
            )
            queries.append(
                Query(
                    f"({base}) ({num}|{sxe})",
                    (Query(f"{base} {num}", narrower), Query(f"{base} {sxe}")),
                )
            )
    if fulls:
        split = tuple(Query(f) for f in fulls) if ep is None and len(fulls) > 1 else ()
        queries.append(Query(_any_of(fulls), split))
    if season and season > 1 and ep is not None:
        # Packs "Título (Season 2)", "Título S02 (Batch)": el título base con la temporada.
        n = season
        for base in _unique([_base(t) for t in titles]):
            parts = (f"{base} S{n:02d}", f"{base} Season", f"{base} {_ordinal(n)}")
            queries.append(
                Query(f"({base}) (S{n:02d}|Season|{_ordinal(n)})", tuple(map(Query, parts)))
            )
    return queries


def _ordinal(n: int) -> str:
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n if n < 20 else n % 10, 'th') }"


def bases(titles: list[str]) -> list[str]:
    """Los títulos tal como se buscan (sin temporada ni palabras con apóstrofe)."""
    return _unique([_base(t) for t in titles])


def _base(title: str) -> str:
    return clean_query(_SEASON_MARK.sub(" ", title)) or clean_query(title)
