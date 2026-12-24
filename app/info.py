"""Ficha ampliada con AniList: estudio, próximo episodio, precuela/secuela, reparto de voces
y los demás papeles de cada actor. La ficha base y los torrents siguen siendo de Kitsu."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import date, timedelta

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.cache import TTLCache
from app.discover import ANILIST, FORMAT, KITSU
from app.names import with_en
from app.watchlist import watchlist

log = logging.getLogger("monfianime.info")
router = APIRouter()
# AniList: 30 peticiones/min (medido). Lo que está en emisión caduca antes por el próximo ep.
_info = TTLCache(ttl=3 * 3600, maxsize=512)
_cast = TTLCache(ttl=24 * 3600, maxsize=512)
_staff = TTLCache(ttl=24 * 3600, maxsize=512)
_ids = TTLCache(ttl=7 * 24 * 3600, maxsize=4096)

CAST_FIELDS = """pageInfo { hasNextPage } edges { role
  node { id name { full } image { medium } }
  ja: voiceActors(language: JAPANESE, sort: [RELEVANCE]) { id name { full } image { medium } }
  es: voiceActors(language: SPANISH, sort: [RELEVANCE]) { id name { full } image { medium } } }"""
INFO_QUERY = (
    """query ($id: Int) { Media(id: $id, type: ANIME) {
  id title { romaji english native } status source season seasonYear duration episodes format
  genres siteUrl averageScore popularity
  startDate { year month day } endDate { year month day }
  studios { edges { isMain node { id name } } }
  nextAiringEpisode { episode airingAt }
  relations { edges { relationType(version: 2) node { id type format status seasonYear episodes
    startDate { year } title { romaji english } coverImage { large } } } }
  characters(sort: [ROLE, RELEVANCE], perPage: 18) { """
    + CAST_FIELDS
    + " } } }"
)
CAST_QUERY = (
    "query ($id: Int, $page: Int) { Media(id: $id, type: ANIME) { "
    "characters(sort: [ROLE, RELEVANCE], perPage: 18, page: $page) { " + CAST_FIELDS + " } } }"
)
STAFF_QUERY = """query ($id: Int, $page: Int) { Staff(id: $id) {
  id name { full native } image { large } homeTown siteUrl
  characterMedia(sort: [POPULARITY_DESC], perPage: 25, page: $page) {
    pageInfo { hasNextPage }
    edges { characterRole characters { name { full } image { medium } }
      node { id type format seasonYear isAdult title { romaji english } coverImage { large } } } }
} }"""
SEARCH_QUERY = """query ($q: String) { Page(perPage: 8) { media(search: $q, type: ANIME) {
  id seasonYear startDate { year } title { romaji english } } } }"""

AIRING_QUERY = """query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, type: ANIME) {
  id status episodes startDate { year month day } endDate { year month day }
  nextAiringEpisode { episode airingAt } } } }"""

STATUS = {"FINISHED": "Terminado", "RELEASING": "En emisión", "NOT_YET_RELEASED": "Anunciado",
          "CANCELLED": "Cancelado", "HIATUS": "En pausa"}  # fmt: skip
SOURCE = {"MANGA": "Manga", "LIGHT_NOVEL": "Novela ligera", "VISUAL_NOVEL": "Novela visual",
          "VIDEO_GAME": "Videojuego", "ORIGINAL": "Original", "NOVEL": "Novela",
          "WEB_NOVEL": "Novela web", "WEB_MANGA": "Manga web", "GAME": "Juego",
          "DOUJINSHI": "Doujinshi", "ANIME": "Anime", "COMIC": "Cómic",
          "MULTIMEDIA_PROJECT": "Proyecto multimedia", "LIVE_ACTION": "Imagen real",
          "PICTURE_BOOK": "Libro ilustrado", "OTHER": "Otro"}  # fmt: skip
SEASON = {"WINTER": "Invierno", "SPRING": "Primavera", "SUMMER": "Verano", "FALL": "Otoño"}
RELATION = {"PARENT": "Historia principal", "SIDE_STORY": "Historia paralela",
            "SPIN_OFF": "Spin-off", "ALTERNATIVE": "Versión alternativa", "SUMMARY": "Resumen",
            "COMPILATION": "Recopilación", "CONTAINS": "Incluye", "CHARACTER": "Mismo personaje",
            "OTHER": "Relacionado"}  # fmt: skip
ROLE = {"MAIN": "Protagonista", "SUPPORTING": "Secundario", "BACKGROUND": "De fondo"}


def norm(title: str) -> str:
    return re.sub(r"\W+", "", title or "").lower()


async def _query(client: httpx.AsyncClient, query: str, variables: dict) -> dict:
    r = await client.post(ANILIST, json={"query": query, "variables": variables}, timeout=15)
    r.raise_for_status()
    return r.json()["data"]


async def anilist_id(client: httpx.AsyncClient, kitsu_id: str, title: str, year: str) -> int | None:
    """Id de AniList: por el mapeo de Kitsu y, si no hay, por título idéntico (mejor nada que
    la ficha de otra temporada)."""
    if (hit := _ids.get(kitsu_id)) is not None:
        return hit
    r = await client.get(
        f"{KITSU}/anime/{kitsu_id}/mappings", params={"page[limit]": 20}, timeout=10
    )
    r.raise_for_status()
    attrs = [m.get("attributes") or {} for m in r.json().get("data", [])]
    found = next((m["externalId"] for m in attrs if m.get("externalSite") == "anilist/anime"), "")
    aid = int(found) if str(found).isdigit() else None
    if aid is None and title:
        data = await _query(client, SEARCH_QUERY, {"q": title})
        for m in data["Page"]["media"]:
            y = m.get("seasonYear") or (m.get("startDate") or {}).get("year")
            if norm(title) in {norm(t) for t in m["title"].values()} and (
                not year or not y or str(y) == year
            ):
                aid = m["id"]
                break
    if aid is not None:
        _ids.set(kitsu_id, aid)
    return aid


# --- episodios nuevos de lo que sigues -------------------------------------------------------

_airing = TTLCache(ttl=20 * 60, maxsize=256)
_IDS_PATH = config.DATA_DIR / "anilist_ids.json"  # kitsu → anilist (no cambia nunca)


async def kitsu_to_anilist(client: httpx.AsyncClient, ids: list[str]) -> dict[str, int]:
    """Ids de AniList de muchos animes de Kitsu, de 20 en 20."""
    out: dict[str, int] = {}

    async def chunk(part: list[str]) -> None:
        params = {"filter[id]": ",".join(part), "include": "mappings", "page[limit]": 20,
                  "fields[anime]": "mappings"}  # fmt: skip
        try:
            r = await client.get(f"{KITSU}/anime", params=params, timeout=15)
            r.raise_for_status()
            j = r.json()
            maps = {m["id"]: m.get("attributes") or {} for m in j.get("included", [])}
            for e in j.get("data", []):
                rel = ((e.get("relationships") or {}).get("mappings") or {}).get("data") or []
                for m in (maps.get(x["id"], {}) for x in rel):
                    if m.get("externalSite") == "anilist/anime" and m["externalId"].isdigit():
                        out[e["id"]] = int(m["externalId"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            log.info("Mapeo de Kitsu: %s", e)

    await asyncio.gather(*(chunk(ids[i : i + 20]) for i in range(0, len(ids), 20)))
    return out


async def anilist_to_kitsu(client: httpx.AsyncClient, ids: list[int]) -> dict[int, dict]:
    """Fichas de Kitsu ({id, attributes}) de muchos animes de AniList."""
    out: dict[int, dict] = {}

    async def chunk(part: list[int]) -> None:
        params = {"filter[externalSite]": "anilist/anime", "include": "item", "page[limit]": 20,
                  "filter[externalId]": ",".join(map(str, part))}  # fmt: skip
        try:
            r = await client.get(f"{KITSU}/mappings", params=params, timeout=15)
            r.raise_for_status()
            j = r.json()
            items = {x["id"]: x for x in j.get("included", []) if x.get("type") == "anime"}
            for m in j.get("data", []):
                item = ((m.get("relationships") or {}).get("item") or {}).get("data") or {}
                if item.get("id") in items:
                    out[int(m["attributes"]["externalId"])] = items[item["id"]]
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            log.info("Mapeo de AniList: %s", e)

    await asyncio.gather(*(chunk(ids[i : i + 20]) for i in range(0, len(ids), 20)))
    return out


async def _known_ids(client: httpx.AsyncClient, entries: dict[str, int | None]) -> dict[str, int]:
    """Ids de AniList de esos animes; los que faltan se piden a Kitsu una sola vez."""
    try:
        saved: dict[str, int] = json.loads(_IDS_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        saved = {}
    out = {k: v or saved.get(k) for k, v in entries.items()}
    missing = [k for k, v in out.items() if not v]
    if missing:
        out |= await kitsu_to_anilist(client, missing)
        missing = [k for k in missing if not out.get(k)]
    if missing:
        sem = asyncio.Semaphore(4)

        async def one(k: str) -> None:
            async with sem:
                try:
                    out[k] = await anilist_id(client, k, "", "")
                except (httpx.HTTPError, KeyError, ValueError):
                    pass

        await asyncio.gather(*(one(k) for k in missing))
    new = saved | {k: v for k, v in out.items() if v}
    if new != saved:
        try:
            _IDS_PATH.parent.mkdir(parents=True, exist_ok=True)
            _IDS_PATH.write_text(json.dumps(new), "utf-8")
        except OSError as e:
            log.info("No pude guardar %s: %s", _IDS_PATH.name, e)
    return {k: v for k, v in out.items() if v}


def airing_from(m: dict, now: float | None = None) -> dict:
    """Qué hay emitido: último episodio, el próximo y si ha terminado hace nada."""
    now = now or time.time()
    nxt = m.get("nextAiringEpisode")
    if nxt and nxt["airingAt"] <= now:  # ha salido desde la última consulta
        nxt = {"episode": nxt["episode"] + 1, "airingAt": nxt["airingAt"] + 7 * 86400}
    end = m.get("endDate") or {}
    recent = False
    if m.get("status") == "FINISHED" and end.get("day") and end.get("month"):
        ended = date(end["year"], end["month"], end["day"])
        recent = date.fromtimestamp(now) - ended <= timedelta(days=10)
    aired = nxt["episode"] - 1 if nxt else m.get("episodes")
    if m.get("status") == "NOT_YET_RELEASED":
        aired = 0
    return {"status": m.get("status") or "", "aired": aired, "next": nxt, "recent": recent,
            "start": m.get("startDate") or {}}  # fmt: skip


@router.get("/api/airing")
async def api_airing(request: Request) -> dict:
    """Emisión de lo que hay en "Seguir viendo" y en pendientes, en una sola consulta."""
    from app.webapp import state

    state(request.app)
    entries: dict[str, int | None] = {
        e["id"]: None for e in request.app.state.history.recent() if e.get("id")
    }
    entries |= {e["id"]: e.get("anilist") for e in watchlist(request.app).items()[:60]}
    if not entries:
        return {"items": {}}
    client: httpx.AsyncClient = request.app.state.http
    ids = await _known_ids(client, entries)
    want = sorted(set(ids.values()))
    media = {i: m for i in want if (m := _airing.get(i)) is not None}
    todo = [i for i in want if i not in media]
    try:
        for n in range(0, len(todo), 50):
            data = await _query(client, AIRING_QUERY, {"ids": todo[n : n + 50]})
            for m in data["Page"]["media"]:
                media[m["id"]] = m
                _airing.set(m["id"], m)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.info("Emisión: AniList no responde: %s", e)
    return {"items": {k: airing_from(media[i]) for k, i in ids.items() if i in media}}


def _person(p: dict | None) -> dict | None:
    if not p:
        return None
    return {"id": p["id"], "name": p["name"]["full"], "image": (p.get("image") or {}).get("medium")}


def cast_from(chars: dict) -> dict:
    items = []
    for e in chars.get("edges") or []:
        if not e.get("node"):
            continue
        items.append({
            "character": _person(e["node"]),
            "role": ROLE.get(e.get("role") or "", ""),
            "main": e.get("role") == "MAIN",
            "ja": _person((e.get("ja") or [None])[0]),
            "es": _person((e.get("es") or [None])[0]),
        })  # fmt: skip
    return {"items": items, "more": bool((chars.get("pageInfo") or {}).get("hasNextPage"))}


def _rel_card(n: dict) -> dict:
    t = n.get("title") or {}
    return with_en(
        {
            "anilist": n["id"],
            "title": t.get("romaji") or t.get("english") or "",
            "title_en": t.get("english") or "",
            "poster": (n.get("coverImage") or {}).get("large") or "",
            "year": n.get("seasonYear") or (n.get("startDate") or {}).get("year"),
            "format": FORMAT.get(n.get("format") or "", n.get("format") or ""),
            "episodes": n.get("episodes"),
            "status": n.get("status") or "",
            "status_txt": STATUS.get(n.get("status") or "", ""),
        }
    )


def info_from(m: dict) -> dict:
    prequels, sequels, others = [], [], []
    for e in (m.get("relations") or {}).get("edges") or []:
        n, kind = e.get("node") or {}, e.get("relationType") or "OTHER"
        if n.get("type") != "ANIME" or n.get("format") == "MUSIC":
            continue  # manga original, openings...
        c = _rel_card(n)
        if kind == "PREQUEL":
            prequels.append(c)
        elif kind == "SEQUEL":
            sequels.append(c)
        else:
            others.append(c | {"label": RELATION.get(kind, "Relacionado")})
    studios = (m.get("studios") or {}).get("edges") or []
    t = m.get("title") or {}
    return {
        "anilist": m["id"],
        "url": m.get("siteUrl") or "",
        "native": t.get("native") or "",
        "status": m.get("status") or "",
        "status_txt": STATUS.get(m.get("status") or "", ""),
        "source": SOURCE.get(m.get("source") or "", ""),
        "season": " ".join(
            str(x) for x in (SEASON.get(m.get("season") or ""), m.get("seasonYear")) if x
        ),
        "duration": m.get("duration"),
        "format": FORMAT.get(m.get("format") or "", ""),
        "genres": m.get("genres") or [],
        "start": m.get("startDate") or {},
        "end": m.get("endDate") or {},
        "studios": [s["node"]["name"] for s in studios if s.get("isMain")],
        "producers": [s["node"]["name"] for s in studios if not s.get("isMain")],
        "next": m.get("nextAiringEpisode"),
        "prequels": prequels,
        "sequels": sequels,
        "others": others,
        "cast": cast_from(m.get("characters") or {}),
    }


@router.get("/api/info/{kitsu_id}")
async def api_info(kitsu_id: str, request: Request, title: str = "", year: str = "") -> dict:
    if not kitsu_id.isdigit():
        return {"error": "id no válido"}
    if (hit := _info.get(kitsu_id)) is not None:
        return hit
    client: httpx.AsyncClient = request.app.state.http
    try:
        aid = await anilist_id(client, kitsu_id, title, year)
        if aid is None:
            return {"error": "AniList no tiene este anime"}
        out = info_from((await _query(client, INFO_QUERY, {"id": aid}))["Media"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.warning("Info de %s: %s", kitsu_id, e)
        return {"error": "AniList no responde ahora mismo"}
    _info.set(kitsu_id, out)
    return out


@router.get("/api/cast/{anilist}")
async def api_cast(anilist: int, request: Request, page: int = 2) -> dict:
    if (hit := _cast.get((anilist, page))) is not None:
        return hit
    try:
        data = await _query(request.app.state.http, CAST_QUERY, {"id": anilist, "page": page})
        out = cast_from(data["Media"]["characters"])
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.warning("Reparto de %s: %s", anilist, e)
        return {"items": [], "more": False, "error": "AniList no responde ahora mismo"}
    _cast.set((anilist, page), out)
    return out


def staff_from(s: dict) -> dict:
    roles, seen = [], set()
    media = s.get("characterMedia") or {}
    for e in media.get("edges") or []:
        n = e.get("node") or {}
        if n.get("type") != "ANIME" or n.get("isAdult") or n.get("format") == "MUSIC":
            continue
        ch = next((c for c in e.get("characters") or [] if c), None)
        key = (n["id"], ch and ch["name"]["full"])
        if key in seen:
            continue
        seen.add(key)
        roles.append(_rel_card(n) | {
            "character": ch["name"]["full"] if ch else "",
            "character_image": (ch.get("image") or {}).get("medium") if ch else None,
            "role": ROLE.get(e.get("characterRole") or "", ""),
        })  # fmt: skip
    name = s.get("name") or {}
    return {
        "id": s["id"],
        "name": name.get("full") or "",
        "native": name.get("native") or "",
        "image": (s.get("image") or {}).get("large"),
        "from": s.get("homeTown") or "",
        "url": s.get("siteUrl") or "",
        "roles": roles,
        "more": bool((media.get("pageInfo") or {}).get("hasNextPage")),
    }


def mark_known(roles: list[dict], history: list[dict], pending: list[dict]) -> list[dict]:
    """Señala los animes que ya has visto/empezado o que tienes en pendientes."""
    seen = {norm(e.get("title") or "") for e in history} - {""}
    todo = {norm(e.get("title") or "") for e in pending} - {""}
    todo_ids = {e.get("anilist") for e in pending} - {None}
    out = []
    for r in roles:
        names = {norm(r["title"]), norm(r["title_en"])} - {""}
        mine = "seen" if names & seen else ""
        if not mine and (names & todo or r["anilist"] in todo_ids):
            mine = "pending"
        out.append(r | {"mine": mine})
    return out


@router.get("/api/staff/{staff_id}")
async def api_staff(staff_id: int, request: Request, page: int = 1) -> JSONResponse:
    from app.webapp import state

    out = _staff.get((staff_id, page))
    if out is None:
        try:
            data = await _query(request.app.state.http, STAFF_QUERY, {"id": staff_id, "page": page})
            out = staff_from(data["Staff"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            log.warning("Actor %s: %s", staff_id, e)
            return JSONResponse({"error": "AniList no responde ahora mismo"}, status_code=502)
        _staff.set((staff_id, page), out)
    state(request.app)
    known = mark_known(
        out["roles"],
        list(request.app.state.history.load().values()),
        watchlist(request.app).items(),
    )
    return JSONResponse(out | {"roles": known})
