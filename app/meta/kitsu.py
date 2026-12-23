"""Metadatos de Kitsu: títulos de búsqueda, temporada y tipo."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass

import httpx

from app import config
from app.cache import TTLCache
from app.files import save_json
from app.parsing.release import ROMAN, distinctive_tokens, season_from_title, title_tokens

API = config.KITSU_API + "/anime/"
_cache = TTLCache(ttl=24 * 3600)
log = logging.getLogger("monfianime.kitsu")

# Última ficha buena de cada anime: si Kitsu se cae, lo que ya has abierto se sigue pudiendo ver.
OFFLINE_PATH = config.DATA_DIR / "kitsu.json"
OFFLINE_MAX = 400
RETRY_S = 0.6
_KEEP = ("canonicalTitle", "titles", "posterImage", "coverImage", "startDate", "episodeCount",
         "subtype", "status", "synopsis", "averageRating")  # fmt: skip
_offline: dict[str, dict] | None = None
_SEASON_WORDS = re.compile(
    r"\b\d{1,2}(?:st|nd|rd|th)\s+Season\b|\bSeason\s*\d{1,2}\b|\bS\d{1,2}\b", re.I
)

# "Cyberpunk: Edgerunners II", "Mushoku Tensei II: Isekai..." → temporada 2.
_ROMAN_TITLE = re.compile(r"\s(II|III|IV|VI|VII|VIII|IX)\s*(?::|$)")

# Títulos de temporadas posteriores sin número explícito: no se puede asumir S1.
_AMBIGUOUS = re.compile(r"\b(?:II|III|IV|VI|VII|VIII|IX)\b|(?i:Final Season|\bPart\b|\bCour\b)")


@dataclass(frozen=True)
class AnimeMeta:
    kitsu_id: str
    titles: tuple[str, ...]
    season: int | None  # None = desconocida, no filtrar por temporada
    episode_count: int | None
    subtype: str

    @property
    def is_movie(self) -> bool:
        return self.subtype.lower() == "movie"

    @property
    def known_numbers(self) -> frozenset[int]:
        return frozenset(int(n) for t in self.titles for n in re.findall(r"\d+", t))


def _is_latin(s: str) -> bool:
    return all(ord(c) < 0x3000 for c in s)  # admite guiones/comillas tipográficas, no CJK


def meta_from_attributes(kitsu_id: str, a: dict) -> AnimeMeta:
    titles_map = a.get("titles") or {}
    candidates = [
        titles_map.get("en_jp"),
        a.get("canonicalTitle"),
        titles_map.get("en"),
        titles_map.get("en_us"),
    ]
    titles: list[str] = []
    for t in candidates:
        t = (t or "").replace("’", "'").strip()
        if t and _is_latin(t) and t.lower() not in (x.lower() for x in titles):
            titles.append(t)

    subtype = a.get("subtype") or ""
    season: int | None = None
    if subtype.lower() != "movie":
        found = [s for t in titles if (s := season_from_title(t)) is not None]
        roman = [ROMAN[m.group(1)] for t in titles if (m := _ROMAN_TITLE.search(t))]
        if found:
            season = found[0]
        elif roman:
            season = roman[0]
        elif not any(_AMBIGUOUS.search(t) for t in titles):
            season = 1
    return AnimeMeta(kitsu_id, tuple(titles), season, a.get("episodeCount"), subtype)


def sibling_markers(meta: AnimeMeta, entries: list[dict]) -> tuple[tuple[str, ...], ...]:
    """Palabras distintivas de las otras entradas de la franquicia (resultados de búsqueda de
    Kitsu). Solo cuentan como hermanas las entradas cuyo título contiene uno de los nuestros
    (la búsqueda de Kitsu es difusa y trae animes ajenos)."""
    own_titles = [set(distinctive_tokens(t, set())) for t in meta.titles]
    own = set().union(*own_titles) if own_titles else set()
    markers: list[tuple[str, ...]] = []
    for e in entries:
        if e.get("id") == meta.kitsu_id or e.get("type", "anime") != "anime":
            continue
        a = e.get("attributes") or {}
        if (a.get("subtype") or "").lower() == "music":
            continue
        titles = {a.get("canonicalTitle"), *(a.get("titles") or {}).values()}
        for t in filter(None, titles):
            t = t.replace("’", "'")
            if not _is_latin(t):
                continue
            tokens = set(distinctive_tokens(t, set()))
            if not any(o and o <= tokens for o in own_titles):
                continue
            if m := distinctive_tokens(t, own):
                markers.append(m)
    return tuple(dict.fromkeys(markers))


# Spin-offs de cortos que a menudo no tienen entrada propia en Kitsu (p.ej. "Super no Ura de
# Yani Suu Futari Mini"): la palabra marca otra entrada si no está en nuestros títulos.
SPINOFF_WORDS = ("mini", "petit", "puchi", "chibi")


def spinoff_markers(meta: AnimeMeta) -> tuple[tuple[str, ...], ...]:
    own = {t for title in meta.titles for t in title_tokens(title)}
    return tuple((w,) for w in SPINOFF_WORDS if w not in own)


async def get_sibling_markers(
    client: httpx.AsyncClient, meta: AnimeMeta
) -> tuple[tuple[str, ...], ...]:
    """Cacheado 24 h. Si Kitsu falla, no se filtra (mejor un falso positivo que perder)."""
    key = ("siblings", meta.kitsu_id)
    if (hit := _cache.get(key)) is not None:
        return hit + spinoff_markers(meta)
    base = _SEASON_WORDS.sub(" ", meta.titles[0]) if meta.titles else ""
    try:
        r = await client.get(
            API.rstrip("/"),
            params={"filter[text]": base, "page[limit]": "20"},
            headers={"Accept": "application/vnd.api+json"},
        )
        r.raise_for_status()
        data = r.json().get("data")
        markers = sibling_markers(meta, data if isinstance(data, list) else [])
    except (httpx.HTTPError, ValueError):
        return spinoff_markers(meta)
    _cache.set(key, markers)
    return markers + spinoff_markers(meta)


def _saved() -> dict[str, dict]:
    global _offline
    if _offline is None:
        try:
            _offline = json.loads(OFFLINE_PATH.read_text("utf-8"))
        except (OSError, ValueError):
            _offline = {}
    return _offline


def _remember(kitsu_id: str, data: dict) -> None:
    saved, now = _saved(), time.time()
    if now - saved.get(kitsu_id, {}).get("at", 0) < 86400:
        return
    a = data.get("attributes") or {}
    saved[kitsu_id] = {"at": now, "a": {k: a[k] for k in _KEEP if k in a}}
    for k in sorted(saved, key=lambda k: saved[k]["at"])[:-OFFLINE_MAX]:
        del saved[k]
    try:
        save_json(OFFLINE_PATH, saved, indent=None)
    except OSError as e:
        log.info("No pude guardar la ficha: %s", e)


async def get_anime(client: httpx.AsyncClient, kitsu_id: str) -> dict:
    """{id, attributes} de Kitsu. Un corte o un 5xx se reintenta; si sigue, la última guardada."""
    for last in (False, True):
        try:
            r = await client.get(
                API + kitsu_id, headers={"Accept": "application/vnd.api+json"}, timeout=10
            )
            r.raise_for_status()
            data = r.json()["data"]
            _remember(kitsu_id, data)
            return data
        except (httpx.HTTPError, ValueError) as e:
            code = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else 0
            if 400 <= code < 500 and code != 429:
                raise
            if not last:
                await asyncio.sleep(RETRY_S)
                continue
            if (hit := _saved().get(kitsu_id)) is None:
                if isinstance(e, ValueError):
                    raise httpx.DecodingError("Kitsu no ha mandado JSON") from e
                raise
            log.warning("Kitsu no contesta (%s): uso la ficha guardada de %s", e, kitsu_id)
            return {"id": kitsu_id, "attributes": hit["a"]}
    raise AssertionError


async def get_meta(client: httpx.AsyncClient, kitsu_id: str) -> AnimeMeta:
    if (hit := _cache.get(kitsu_id)) is not None:
        return hit
    data = await get_anime(client, kitsu_id)
    meta = meta_from_attributes(kitsu_id, data["attributes"])
    _cache.set(kitsu_id, meta)
    return meta
