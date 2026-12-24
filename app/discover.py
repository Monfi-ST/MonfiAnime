"""Descubrir anime con AniList (temporada, tendencias, populares, mejor valorados y géneros)
y pasar de un anime de AniList a su ficha de Kitsu (la que usa la búsqueda de torrents)."""

from __future__ import annotations

import logging
from datetime import date

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.cache import TTLCache
from app.names import with_en

log = logging.getLogger("monfianime.discover")
router = APIRouter()
ANILIST = "https://graphql.anilist.co"
KITSU = config.KITSU_API
_sections = TTLCache(ttl=60 * 60)
_kitsu_ids = TTLCache(ttl=7 * 24 * 3600, maxsize=4096)

FIELDS = """id idMal title { romaji english } coverImage { extraLarge large color } bannerImage
  averageScore popularity episodes format status seasonYear genres
  nextAiringEpisode { episode }"""
GENRES = [
    ("action", "Acción", "Action"),
    ("romance", "Romance", "Romance"),
    ("comedy", "Comedia", "Comedy"),
    ("fantasy", "Fantasía", "Fantasy"),
    ("slice", "Slice of life", "Slice of Life"),
    ("mystery", "Misterio", "Mystery"),
    ("scifi", "Ciencia ficción", "Sci-Fi"),
    ("sports", "Deportes", "Sports"),
]
FORMAT = {"TV": "TV", "TV_SHORT": "TV corto", "MOVIE": "Película", "OVA": "OVA", "ONA": "ONA",
          "SPECIAL": "Especial"}  # fmt: skip


def current_season(today: date | None = None) -> tuple[str, int]:
    """Temporada de emisión japonesa (ene-mar invierno, abr-jun primavera...)."""
    d = today or date.today()
    return ("WINTER", "SPRING", "SUMMER", "FALL")[(d.month - 1) // 3], d.year


def build_query() -> tuple[str, dict]:
    season, year = current_season()
    parts = [
        f"season: Page(perPage: 20) {{ media(type: ANIME, season: {season}, seasonYear: {year}, "
        f"sort: POPULARITY_DESC, isAdult: false) {{ {FIELDS} }} }}",
        f"trending: Page(perPage: 20) {{ media(type: ANIME, sort: TRENDING_DESC, isAdult: false) "
        f"{{ {FIELDS} }} }}",
        f"popular: Page(perPage: 20) {{ media(type: ANIME, sort: POPULARITY_DESC, isAdult: false) "
        f"{{ {FIELDS} }} }}",
        f"top: Page(perPage: 20) {{ media(type: ANIME, sort: SCORE_DESC, isAdult: false, "
        f"popularity_greater: 20000) {{ {FIELDS} }} }}",
    ]
    for key, _, genre in GENRES:
        parts.append(
            f'g_{key}: Page(perPage: 20) {{ media(type: ANIME, genre: "{genre}", '
            f"sort: POPULARITY_DESC, isAdult: false) {{ {FIELDS} }} }}"
        )
    return "query {\n" + "\n".join(parts) + "\n}", {"season": season, "year": year}


def card(m: dict) -> dict:
    t = m.get("title") or {}
    cover = m.get("coverImage") or {}
    return with_en(
        {
            "anilist": m.get("id"),
            "title": t.get("romaji") or t.get("english") or "",
            "title_en": t.get("english") or "",
            "poster": cover.get("extraLarge") or cover.get("large") or "",
            "color": cover.get("color") or "",
            "banner": m.get("bannerImage") or "",
            "score": m.get("averageScore"),
            "year": m.get("seasonYear"),
            "format": FORMAT.get(m.get("format") or "", m.get("format") or ""),
            "episodes": m.get("episodes"),
            "airing": (m.get("nextAiringEpisode") or {}).get("episode"),
            "genres": m.get("genres") or [],
        }
    )


SEASON_ES = {"WINTER": "invierno", "SPRING": "primavera", "SUMMER": "verano", "FALL": "otoño"}


@router.get("/api/discover")
async def discover(request: Request) -> JSONResponse:
    if (hit := _sections.get("all")) is not None:
        return JSONResponse(hit)
    client: httpx.AsyncClient = request.app.state.http
    query, info = build_query()
    try:
        r = await client.post(ANILIST, json={"query": query}, timeout=20)
        r.raise_for_status()
        data = r.json()["data"]
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.warning("AniList no responde: %s", e)
        return JSONResponse({"sections": [], "error": "AniList no responde ahora mismo"})
    names = [
        ("season", f"Temporada de {SEASON_ES[info['season']]} {info['year']}"),
        ("trending", "En tendencia"),
        ("top", "Mejor valorados"),
        ("popular", "Los más vistos"),
        *[(f"g_{k}", label) for k, label, _ in GENRES],
    ]
    out = {
        "sections": [
            {"key": key, "title": title, "items": [card(m) for m in data[key]["media"]]}
            for key, title in names
            if data.get(key)
        ]
    }
    _sections.set("all", out)
    return JSONResponse(out)


@router.get("/api/kitsu_for/{anilist_id}")
async def kitsu_for(anilist_id: int, request: Request, title: str = "") -> JSONResponse:
    """Ficha de Kitsu de un anime de AniList: por el mapeo de Kitsu y, si no, por título."""
    if (hit := _kitsu_ids.get(anilist_id)) is not None:
        return JSONResponse({"kitsu_id": hit})
    client: httpx.AsyncClient = request.app.state.http
    kid = None
    try:
        r = await client.get(
            f"{KITSU}/mappings",
            params={
                "filter[externalSite]": "anilist/anime",
                "filter[externalId]": anilist_id,
                "include": "item",
            },  # fmt: skip
            timeout=10,
        )
        inc = [x for x in r.json().get("included", []) if x.get("type") == "anime"]
        kid = inc[0]["id"] if inc else None
        if kid is None and title:
            r = await client.get(
                f"{KITSU}/anime", params={"filter[text]": title, "page[limit]": 1}, timeout=10
            )
            found = r.json().get("data") or []
            kid = found[0]["id"] if found else None
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("Kitsu no responde para AniList %s: %s", anilist_id, e)
    if kid is None:
        return JSONResponse({"error": "No encuentro este anime en Kitsu"}, status_code=404)
    _kitsu_ids.set(anilist_id, kid)
    return JSONResponse({"kitsu_id": kid})
