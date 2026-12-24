""" "Vistos": lo que has terminado, tu nota, y apuntar de golpe una lista pegada."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import unicodedata

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.discover import KITSU
from app.info import _known_ids, _query, anilist_to_kitsu, kitsu_to_anilist
from app.names import with_en
from app.watchlist import watchlist

log = logging.getLogger("monfianime.library")
router = APIRouter()
MAX_LINES = 600
SURE, MAYBE = 0.8, 0.45

_BULLET = re.compile(r"^\s*(?:[-*•·>]+|\d{1,3}[.)](?=\s))\s*")
# La nota tiene que ir separada ("Título - 9", "Título (8.5)", "9/10") o llevar decimales:
# hay títulos que acaban en número (White Album 2, 86, Mob Psycho 100).
_SCORE = re.compile(
    r"\s*(?:[-–—:|=→,;\t(\[]\s*(?P<a>10(?:[.,]0+)?|\d(?:[.,]\d+)?)\s*(?:/\s*10)?"
    r"|\s(?P<b>10(?:[.,]0+)?|\d(?:[.,]\d+)?)\s*/\s*10|\s(?P<c>\d[.,]\d+))\s*[)\]]?\s*$"
)


def parse_line(line: str) -> tuple[str, float | None] | None:
    s = _BULLET.sub("", line.strip().strip("|").strip())
    score = None
    if m := _SCORE.search(s):
        if s[: m.start()].strip():
            score = float((m["a"] or m["b"] or m["c"]).replace(",", "."))
            s = s[: m.start()]
    s = s.strip(" \t-–—:|\"'«»")
    return (s, score) if re.search(r"\w", s) else None


def words(s: str) -> list[str]:
    s = unicodedata.normalize("NFD", (s or "").lower())
    return re.findall(r"[a-z0-9]+", "".join(c for c in s if not unicodedata.combining(c)))


def similarity(asked: str, name: str) -> float:
    a, b = words(asked), words(name)
    if not a or not b:
        return 0.0
    if a == b or "".join(a) == "".join(b):
        return 1.0
    s = 2 * len(set(a) & set(b)) / (len(set(a)) + len(set(b)))
    if b[: len(a)] == a:
        return max(s, 0.86)  # "Mushoku Tensei" → "Mushoku Tensei: Isekai Ittara…"
    return max(s, 0.7) if len(a) >= 3 and set(a) <= set(b) else s


def _item(e: dict) -> dict:
    from app.webapp import _card

    c = _card(e)
    return {
        "id": c["id"],
        "title": c["title"],
        "title_en": c["title_en"],
        "poster": c["poster"],
        "year": c["year"],
        "subtype": c["subtype"],
        "film": c["subtype"] == "movie",
        "total": c["episodes"],
        "status": c["status"],
    }


_EDITION = re.compile(r"\s*\((?:TV|(?P<year>(?:19|20)\d\d))\)", re.I)


def _side(x: dict) -> bool:
    """OVA, especial o corto suelto: casi nunca es lo que se apunta como "visto"."""
    short = (x["total"] or 99) <= 4
    return x["subtype"] in ("OVA", "special", "music") or (x["subtype"] == "ONA" and short)


def _remake(asked: str, found: list[dict]) -> bool:
    """Hay dos series con el mismo título (Ranma 1989 y 2024): no se puede adivinar."""

    def same(x: dict) -> bool:
        names = (x["title"], x["title_en"])
        return any(similarity(asked, _EDITION.sub("", n or "")) == 1 for n in names)

    series = [x for x in found if x["subtype"] == "TV" and same(x)]
    years = [m["year"] for x in series if (m := _EDITION.search(x["title"])) and m["year"]]
    return len(series) > 1 and bool(years) and not _EDITION.search(asked)


def best(asked: str, entries: list[dict], extra: dict[str, list[str]] | None = None) -> list[dict]:
    """Candidatos ordenados: parecido del título y, a igualdad, el más conocido y la serie."""
    out = []
    for e in entries:
        a = e.get("attributes") or {}
        names = [a.get("canonicalTitle"), *(a.get("titles") or {}).values()]
        names += (a.get("abbreviatedTitles") or []) + (extra or {}).get(e["id"], [])
        s = max(similarity(asked, n) for n in [*names, ""])
        # "Título (TV)" es "Título": solo cede ante uno idéntico.
        plain = [_EDITION.sub("", n) for n in names if n and _EDITION.search(n)]
        s = max([s, *(0.97 * similarity(asked, n) for n in plain)])
        item = _item(e) | {"sim": round(s, 2)}
        rank = s + min(0.25, math.log10(1 + (a.get("userCount") or 0)) / 22)
        rank -= {"music": 0.4, "special": 0.3, "OVA": 0.1, "movie": 0.08}.get(a.get("subtype"), 0)
        rank -= 0.2 if _side(item) else 0
        out.append((rank, item))
    return [x for _, x in sorted(out, key=lambda t: -t[0])]


SEARCH = """query ($q: String) { Page(perPage: 6) { media(search: $q, type: ANIME) { id
  title { romaji english } synonyms } } }"""


async def _second_opinion(client: httpx.AsyncClient, asked: str, entries: list[dict]) -> list[dict]:
    """AniList conoce más nombres (en inglés, abreviados). Solo para lo dudoso: 30/min."""
    try:
        media = (await _query(client, SEARCH, {"q": asked}))["Page"]["media"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.info("Lista: AniList con «%s»: %s", asked, e)
        return []
    cards = await anilist_to_kitsu(client, [m["id"] for m in media])
    names = {
        cards[m["id"]]["id"]: [*m["title"].values(), *(m.get("synonyms") or [])]
        for m in media
        if m["id"] in cards
    }
    merged = {e["id"]: e for e in [*entries, *cards.values()]}
    return best(asked, list(merged.values()), names)[:5]


async def match(client: httpx.AsyncClient, text: str, one_title: bool = False) -> list[dict]:
    """`one_title`: buscado a mano, tal cual (sin nota) y preguntando siempre a los dos sitios."""
    lines = [p for ln in text.splitlines()[:MAX_LINES] if (p := parse_line(ln))]
    if one_title:
        lines = [(text.strip()[:200], None)]
    sem = asyncio.Semaphore(5)

    async def one(asked: str, score: float | None) -> dict:
        found: list[dict] = []
        data: list[dict] = []
        async with sem:
            for wait in (0, 2):
                await asyncio.sleep(wait)
                try:
                    r = await client.get(
                        f"{KITSU}/anime",
                        params={"filter[text]": asked, "page[limit]": 8},
                        timeout=12,
                    )
                    r.raise_for_status()
                    data = r.json().get("data", [])
                    found = best(asked, data)[:5]
                    break
                except (httpx.HTTPError, ValueError) as e:
                    log.info("Lista: «%s»: %s", asked, e)
            if one_title or not found or found[0]["sim"] < SURE or _side(found[0]):
                found = await _second_opinion(client, asked, data) or found
        sim = found[0]["sim"] if found else 0
        level = "sure" if sim >= SURE else "maybe" if sim >= MAYBE else "none"
        if level == "sure" and (_side(found[0]) or _remake(asked, found)):
            level = "maybe"
        return {"asked": asked, "score": score, "level": level, "options": found}

    return list(await asyncio.gather(*(one(*p) for p in lines)))


SEQUELS = """query ($ids: [Int]) { Page(perPage: 50) { media(id_in: $ids, type: ANIME) { id
  relations { edges { relationType(version: 2) node { id type format status isAdult } } } } } }"""


async def _patient(client: httpx.AsyncClient, query: str, variables: dict) -> dict:
    """Con listas largas AniList corta (429, ~20 seguidas): se espera lo que pida y se sigue."""
    for _ in range(2):
        try:
            return await _query(client, query, variables)
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 429:
                raise
            wait = e.response.headers.get("retry-after", "")
            await asyncio.sleep(min(int(wait) if wait.isdigit() else 60, 65))
    return await _query(client, query, variables)


async def seasons(client: httpx.AsyncClient, kitsu_ids: list[str]) -> list[dict]:
    """Continuaciones ya terminadas de esos animes (en cadena: 2ª, 3ª…), con su origen."""
    origin = {a: k for k, a in (await kitsu_to_anilist(client, kitsu_ids)).items()}
    todo, found = list(origin), []
    known = set(origin)
    for _ in range(6):
        nxt = []
        for i in range(0, len(todo), 50):
            data = await _patient(client, SEQUELS, {"ids": todo[i : i + 50]})
            for m in data["Page"]["media"]:
                for e in (m.get("relations") or {}).get("edges") or []:
                    n = e.get("node") or {}
                    if (
                        e.get("relationType") == "SEQUEL"
                        and n.get("type") == "ANIME"
                        and n.get("status") == "FINISHED"
                        and n.get("format") in ("TV", "TV_SHORT", "ONA", "MOVIE")
                        and n["id"] not in known
                    ):
                        known.add(n["id"])
                        origin[n["id"]] = origin[m["id"]]
                        nxt.append(n["id"])
        found += nxt
        todo = nxt
        if not todo:
            break
    cards = await anilist_to_kitsu(client, found)
    return [_item(cards[a]) | {"of": origin[a]} for a in found if a in cards]


def _hist(request: Request):  # noqa: ANN202
    from app.webapp import state

    state(request.app)
    return request.app.state.history


async def _body(request: Request) -> tuple[dict, JSONResponse | None]:
    from app.webapp import _deny, _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return {}, _deny(why)
    return await _json(request), None


@router.get("/api/library")
async def api_library(request: Request) -> dict:
    return {"items": [with_en(e) for e in _hist(request).finished()]}


@router.get("/api/library/seen")
async def api_seen(request: Request) -> dict:
    """Lo visto con su id de AniList (el inicio va con esos), para marcarlo en las carátulas."""
    ids = [x["id"] for x in _hist(request).finished()]
    known = await _known_ids(request.app.state.http, dict.fromkeys(ids)) if ids else {}
    return {"items": [{"id": i, "anilist": known.get(i)} for i in ids]}


@router.post("/api/library/rate")
async def api_rate(request: Request) -> JSONResponse:
    body, no = await _body(request)
    if no:
        return no
    v = body.get("score")
    try:
        score = None if v in (None, "") else round(float(v), 1)
    except (TypeError, ValueError):
        score = -1
    if score is not None and not 0 <= score <= 10:
        return JSONResponse({"error": "La nota va de 0 a 10"}, status_code=400)
    e = _hist(request).rate(str(body.get("kitsu_id", "")), score)
    if not e:
        return JSONResponse({"error": "Márcalo antes como visto"}, status_code=400)
    return JSONResponse({"score": e["score"]})


@router.post("/api/library/match")
async def api_match(request: Request) -> JSONResponse:
    """{text}: una línea por anime, con nota opcional. No apunta nada: solo propone."""
    body, no = await _body(request)
    if no:
        return no
    items = await match(
        request.app.state.http, str(body.get("text", ""))[:60_000], bool(body.get("one"))
    )
    have = {x["id"] for x in _hist(request).finished()}
    return JSONResponse({"items": items, "have": sorted(have)})


@router.post("/api/library/seasons")
async def api_seasons(request: Request) -> JSONResponse:
    body, no = await _body(request)
    if no:
        return no
    ids = [str(x) for x in body.get("ids", []) if str(x).isdigit()][:MAX_LINES]
    try:
        items = await seasons(request.app.state.http, ids)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.warning("Temporadas: %s", e)
        return JSONResponse({"error": "AniList no responde ahora mismo"}, status_code=502)
    return JSONResponse({"items": items})


@router.post("/api/library/import")
async def api_import(request: Request) -> JSONResponse:
    body, no = await _body(request)
    if no:
        return no
    items = []
    for x in body.get("items") or []:
        if not isinstance(x, dict) or not str(x.get("id", "")).isdigit():
            continue
        total, score = x.get("total"), x.get("score")
        ok = isinstance(score, int | float) and 0 <= score <= 10
        items.append({
            "id": str(x["id"]), "title": str(x.get("title") or "")[:200],
            "poster": str(x.get("poster") or "")[:400], "film": bool(x.get("film")),
            "total": total if isinstance(total, int) and 0 < total < 3000 else None,
            "score": round(float(score), 1) if ok else None,
        })  # fmt: skip
    n = _hist(request).add_seen(items[: 2 * MAX_LINES]) if items else 0
    wl = watchlist(request.app)
    pending = wl.load()
    for x in items:
        if x["id"] in pending:
            wl.remove(x["id"])
    return JSONResponse({"added": n, "items": [with_en(e) for e in _hist(request).finished()]})
