"""La app de escritorio: una página (servida por el mismo servidor) para buscar un anime,
elegir episodio y verlo en tu MPV con un clic, con subtítulos en español (los del vídeo,
uno sincronizado o la traducción de la IA local).

Seguridad: solo la propia página puede pedir cosas que lanzan procesos. Las rutas de la app
no llevan CORS, comprueban el Host (contra DNS rebinding), el Origin y un token que solo
está dentro de la página.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from app import config, setup
from app.debrid.base import DebridError
from app.errors import KITSU_DOWN, plain
from app.history import RAW
from app.meta import kitsu
from app.names import shown, with_en
from app.parsing.release import SubsEs
from app.picker import Picker, PlayError
from app.player import Player
from app.probe_store import ProbeStatus
from app.settings import DEFAULTS, Settings, translator_order
from app.watch import History, resume_at, summary
from app.watchlist import watchlist

log = logging.getLogger("monfianime.app")

router = APIRouter()


def _load_token(path: Path = config.DATA_DIR / "app.token") -> str:
    """Token estable entre reinicios (si no, una ventana abierta dejaría de funcionar al
    reiniciar el servidor). Solo vive en este PC y dentro de la página de la app."""
    try:
        tok = path.read_text().strip()
        if len(tok) >= 24:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(24)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(tok)
    except OSError:
        pass
    return tok


TOKEN = _load_token()
WEB = Path(__file__).parent / "web"
STATIC = {"app.css": "text/css", "app.js": "text/javascript", "play.js": "text/javascript",
          "splash.js": "text/javascript",
          "logo.svg": "image/svg+xml",
          "favicon.svg": "image/svg+xml", "icon-180.png": "image/png",
          "icon-512.png": "image/png", "pair.html": "text/html"}  # fmt: skip
KITSU = config.KITSU_API
NO_MPV = "No encuentro el reproductor (MPV). Vuelve a ponerlo en Opciones → asistente"

_ALLOWED_HOSTS = {f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}"}
_ALLOWED_ORIGINS = {f"http://{h}" for h in _ALLOWED_HOSTS}


def is_app_path(path: str) -> bool:
    return path == "/" or path.startswith(("/api/", "/app/"))


def check_request(request: Request, need_token: bool) -> str | None:
    """Motivo del rechazo, o None si la petición viene de la propia app."""
    if getattr(request.state, "remote", False):
        return None  # puerto de casa: ya lo comprobó remote.guard (dispositivo emparejado)
    if request.headers.get("host", "") not in _ALLOWED_HOSTS:
        return "host"
    origin = request.headers.get("origin")
    if origin is not None and origin not in _ALLOWED_ORIGINS:
        return "origin"
    if need_token and not secrets.compare_digest(request.headers.get("x-monfi-token", ""), TOKEN):
        return "token"
    return None


def _deny(why: str) -> JSONResponse:
    return JSONResponse({"error": f"no permitido ({why})"}, status_code=403)


# --- estado de la reproducción (lo que ve la app) -------------------------------------


@dataclass
class PlayState:
    id: int = 0
    stage: str = "idle"  # idle | searching | resolving | playing | error
    text: str = ""
    kitsu_id: str = ""
    ep: int | None = None
    title: str = ""
    release: str = ""
    subs: str = ""  # embedded | sync | translating | translated | none
    job_key: str = ""
    paused: bool = False  # MPV en pausa esperando los subs
    start: float = 0.0  # segundo en el que empieza (al reanudar)
    started: float = field(default_factory=time.time)


def settings(app_) -> Settings:  # noqa: ANN001
    if not hasattr(app_.state, "settings"):
        app_.state.settings = Settings()
    return app_.state.settings


def apply_settings(app_) -> None:  # noqa: ANN001
    """Lo que cambia al guardar opciones: traductores y preferencia de pista española."""
    prefs = settings(app_).data
    tr = app_.state.subs.translation
    if not hasattr(tr, "all_translators"):
        tr.all_translators = list(tr.translators)
    tr.translators = translator_order(prefs["translator"], tr.all_translators)
    state(app_)
    app_.state.player.spanish = prefs["spanish"]


def state(app_) -> PlayState:  # noqa: ANN001
    if not hasattr(app_.state, "play"):
        app_.state.play = PlayState()
        app_.state.player = Player()
        app_.state.history = History()
    return app_.state.play


# --- elección automática ---------------------------------------------------------------


# Sin subs en inglés ni en español: raws japonesas y releases de otros idiomas.
_OTHER = re.compile(
    r"[\u0400-\u04ff]|\b(?:VOSTFR|SUBFRENCH|FRENCH|VF|VOSTA|ITA|iTALiAN|GERMAN"
    r"|GER[ .-]?(?:SUB|DUB)"
    r"|Napisy|POLISH|Legendado|Dublado|PT-?BR|RUS(?:SIAN)?|ARABIC|TURKISH|MPEG2)\b|\.ts$",
    re.IGNORECASE,
)
_ENGLISH = re.compile(r"\b(?:ENG(?:LISH)?|Multi[ .-]?Subs?|Dual[ .-]?Audio)\b", re.IGNORECASE)


def language(rel, it, no_es: bool = False) -> str:  # noqa: ANN001
    """Subtítulos que cabe esperar: es | multi | en | other. "en" = se traduce."""
    if rel.subs_es >= SubsEs.EXPLICIT and not no_es:
        return "es"
    if it.subs:  # comprobado por nekoBT
        return "en" if any(s.startswith("en") for s in it.subs) else "other"
    if rel.subs_es == SubsEs.MULTI:
        return "en" if no_es else "multi"
    if _ENGLISH.search(it.title):
        return "en"
    if _OTHER.search(it.title) or RAW.search(rel.group or "") or RAW.search(it.title):
        return "other"
    return "en"


def pref_key(rel, it, r, p: dict, untranslatable: set | frozenset = frozenset()) -> tuple:  # noqa: ANN001
    """Tus opciones, de más a menos: audio en español (si lo pides), subs en español y
    calidad. Lo que está en otro idioma (ni español ni inglés), al final."""
    res = rel.resolution or 0
    lang = language(rel, it, it.infohash in r.no_es)
    es = lang == "es"
    bad = it.infohash in untranslatable or lang == "other"
    hi = res >= p["min_res"] and (es or not bad)
    if p["priority"] == "quality":
        key = (int(not es and bad), -res, not es)
    else:
        key = (
            0 if es and hi else 1 if hi else 2 if es else 4 if lang == "other" else 3,
            -res,
            False,
        )
    return (not it.audio_es, *key) if p["audio_es"] else key


def play_order(
    r,  # noqa: ANN001
    prefs: dict | None = None,
    untranslatable: set | frozenset = frozenset(),
    last_resort: bool = False,
    pending: bool = False,
) -> list[tuple]:
    """Qué probar, en orden, según las preferencias. Por defecto (priority=es): subs ES en
    buena calidad (min_res..max_res, 4K incluido) > buena calidad (se traduce) > subs ES >
    el resto; con priority=quality, la mayor resolución primero y el español después. Dentro
    de cada nivel, más resolución primero, luego lo que se sabe que funciona (⚡) y luego lo
    no sondeado (salvo ❔). Nunca 🚫, ⏳ ni ⚠️ ni nada por encima de max_res.
    `last_resort` añade los ❔; `pending`, los ⏳ (para elegir cuál descargar)."""
    p = {**DEFAULTS, **(prefs or {})}
    out = []
    for i, (rel, it) in enumerate(r.ranked):
        st = r.statuses.get(it.infohash)
        est = r.estimates.get(it.infohash)
        if st not in (ProbeStatus.CACHED, None) and not (pending and st == ProbeStatus.NOT_CACHED):
            continue
        if not last_resort and st is None and est is not None and est.likely_blocked:
            continue
        res = rel.resolution or 0
        if res > p["max_res"]:
            continue
        if not p["packs"] and rel.is_pack:
            continue
        if p["max_size_gb"] and not rel.is_pack and it.size > p["max_size_gb"] * 1024**3:
            continue
        key = pref_key(rel, it, r, p, untranslatable)
        out.append((key, st != ProbeStatus.CACHED, i, rel, it))
    out.sort(key=lambda x: (x[0], x[1], x[2]))
    return [(rel, it, not unknown) for _, unknown, _, rel, it in out]


def _untranslatable(app_) -> set[str]:  # noqa: ANN001
    """Vídeos sin subs ES cuyas pistas inglesas solo traen carteles: la IA no puede con ellos,
    así que bajan como si no tuvieran buena calidad."""
    subs = getattr(app_.state, "subs", None)
    return getattr(subs, "signs_only", set())


_SECTION = {  # primero lo que se puede ver ya; lo bloqueado, al final
    ProbeStatus.CACHED: 0, None: 1, ProbeStatus.NOT_CACHED: 3,
    ProbeStatus.UNAVAILABLE: 4, ProbeStatus.BLOCKED: 4, ProbeStatus.DEAD: 5,
}  # fmt: skip


def list_order(r, prefs: dict, untranslatable: set | frozenset = frozenset()) -> list[tuple]:  # noqa: ANN001
    """La lista de la app: por estado y, dentro, según tus opciones."""

    def key(x: tuple) -> tuple:
        rel, it = x
        st, est = r.statuses.get(it.infohash), r.estimates.get(it.infohash)
        section = 2 if st is None and est is not None and est.likely_blocked else _SECTION[st]
        too_big = (rel.resolution or 0) > prefs["max_res"]
        return (section, too_big, pref_key(rel, it, r, prefs, untranslatable))

    return sorted(r.ranked, key=key)


def stream_item(r, rel, it, checking: bool = False) -> dict:  # noqa: ANN001
    st = r.statuses.get(it.infohash)
    est = r.estimates.get(it.infohash)
    es = (
        "verified" if rel.subs_es == SubsEs.VERIFIED
        else "no" if it.infohash in r.no_es
        else {SubsEs.EXPLICIT: "title", SubsEs.MULTI: "multi"}.get(rel.subs_es, "")
    )  # fmt: skip
    status = st.value if st else ("likely_blocked" if est and est.likely_blocked else "unknown")
    if checking and not st:
        status = "checking"
    return {
        "infohash": it.infohash,
        "name": it.title,
        "group": rel.group or "",
        "res": rel.resolution,
        "size": it.size,
        "seeders": it.seeders,
        "pack": rel.is_pack,
        "es": es,
        "lang": language(rel, it, it.infohash in r.no_es),
        "status": status,
        "provider": "tb" if it.infohash in r.via_tb else "rd",
        "audio_es": it.audio_es,
        "source": it.source,
    }


# --- rutas -----------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    if (why := check_request(request, need_token=False)) is not None:
        return HTMLResponse(f"No permitido ({why})", status_code=403)
    from app import remote

    if getattr(request.state, "remote", False):
        if not remote.paired(request):
            html = (WEB / "pair.html").read_text("utf-8")
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})
        html = (WEB / "index.html").read_text("utf-8").replace("__MONFI_TOKEN__", "")
        html = html.replace('content="__MONFI_REMOTE__"', 'content="1"')
    else:
        html = (WEB / "index.html").read_text("utf-8").replace("__MONFI_TOKEN__", TOKEN)
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})


@router.get("/manifest.webmanifest")
async def webmanifest() -> JSONResponse:
    """Para "Añadir a pantalla de inicio": se abre a pantalla completa, como una app."""
    return JSONResponse(
        {"name": "MonfiAnime", "short_name": "MonfiAnime", "start_url": "/",
         "display": "standalone", "background_color": "#0f0b16", "theme_color": "#0f0b16",
         "icons": [{"src": "/app/icon-180.png", "sizes": "180x180", "type": "image/png"},
                   {"src": "/app/icon-512.png", "sizes": "512x512", "type": "image/png"}]},
        media_type="application/manifest+json",
    )  # fmt: skip


@router.get("/app/{name}", response_model=None)
async def static(name: str, request: Request) -> FileResponse | JSONResponse:
    if name not in STATIC:
        return JSONResponse({"error": "no encontrado"}, status_code=404)
    return FileResponse(WEB / name, media_type=STATIC[name], headers={"Cache-Control": "no-cache"})


def _poster(a: dict) -> str:
    img = a.get("posterImage") or {}
    return img.get("medium") or img.get("small") or img.get("original") or ""


def _card(e: dict) -> dict:
    a = e.get("attributes") or {}
    titles = a.get("titles") or {}
    return with_en(
        {
            "id": e.get("id"),
            "title": a.get("canonicalTitle") or titles.get("en_jp") or "",
            "title_en": titles.get("en") or titles.get("en_us") or "",
            "poster": _poster(a),
            "year": (a.get("startDate") or "")[:4],
            "episodes": a.get("episodeCount"),
            "subtype": a.get("subtype") or "",
            "status": a.get("status") or "",
            "synopsis": a.get("synopsis") or "",
            "banner": (
                (a.get("coverImage") or {}).get("large")
                or (a.get("coverImage") or {}).get("original")
                or ""
            ),
            "rating": a.get("averageRating"),
        }
    )


# Filtros de búsqueda (valores que acepta Kitsu; medidos en vivo).
SEARCH_TYPES = {"TV", "movie", "OVA", "ONA", "special"}
SEARCH_STATUS = {"current", "finished", "upcoming"}
SEARCH_GENRES = {"action", "adventure", "comedy", "drama", "fantasy", "romance", "science-fiction",
                 "slice-of-life", "sports", "mystery", "horror", "psychological", "isekai",
                 "mecha", "music", "supernatural", "thriller"}  # fmt: skip
# Con `id` para desempatar: sin él, Kitsu repite y se salta animes entre una tanda y otra.
SEARCH_SORT = {
    "popular": "popularityRank,id",
    "rating": "-averageRating,id",
    "new": "-startDate,id",
}


def search_params(q: str, type: str, status: str, year: str, genre: str, sort: str) -> dict:  # noqa: A002
    """Parámetros de Kitsu; lo que no sea un valor conocido se ignora."""
    p: dict = {"page[limit]": 20}  # máximo de Kitsu (con 40 da 400)
    if q:
        p["filter[text]"] = q
    if type in SEARCH_TYPES:
        p["filter[subtype]"] = type
    if status in SEARCH_STATUS:
        p["filter[status]"] = status
    if year.isdigit() and 1960 <= int(year) <= 2100:
        p["filter[seasonYear]"] = year
    if genre in SEARCH_GENRES:
        p["filter[categories]"] = genre
    if sort in SEARCH_SORT:
        p["sort"] = SEARCH_SORT[sort]
    elif not q:
        p["sort"] = SEARCH_SORT["popular"]  # sin texto: lo más popular con esos filtros
    return p


@router.get("/api/search")
async def api_search(
    request: Request,
    q: str = "",
    type: str = "",  # noqa: A002
    status: str = "",
    year: str = "",
    genre: str = "",
    sort: str = "",
    offset: int = 0,
) -> dict:
    """De 20 en 20 (el máximo de Kitsu): `next` = por dónde seguir, null si no hay más."""
    client: httpx.AsyncClient = request.app.state.http
    params = search_params(q.strip(), type, status, year.strip(), genre, sort)
    if offset > 0:
        params["page[offset]"] = offset
    try:
        r = await client.get(f"{KITSU}/anime", params=params, timeout=10)
        r.raise_for_status()
        j = r.json()
        data = j.get("data", [])
        more = data and (j.get("links") or {}).get("next")
        return {
            "results": [_card(e) for e in data],
            "total": (j.get("meta") or {}).get("count"),
            "next": max(offset, 0) + len(data) if more else None,
        }
    except (httpx.HTTPError, ValueError) as e:
        log.warning("Búsqueda en Kitsu falló: %s", e)
        return {"results": [], "error": KITSU_DOWN}


async def _aired_episodes(client: httpx.AsyncClient, kitsu_id: str) -> int | None:
    """Último episodio ya emitido según Kitsu (para series en emisión sin total)."""
    try:
        r = await client.get(
            f"{KITSU}/anime/{kitsu_id}/episodes",
            params={"sort": "-number", "page[limit]": 20, "fields[episodes]": "number,airdate"},
            timeout=10,
        )
        r.raise_for_status()
    except httpx.HTTPError:
        return None
    today = date.today().isoformat()
    nums = [
        a.get("number")
        for e in r.json().get("data", [])
        if (a := e.get("attributes") or {}).get("number")
        and (not a.get("airdate") or a["airdate"] <= today)
    ]
    return max(nums) if nums else None


@router.get("/api/anime/{kitsu_id}")
async def api_anime(kitsu_id: str, request: Request) -> JSONResponse:
    client: httpx.AsyncClient = request.app.state.http
    try:
        card = _card(await kitsu.get_anime(client, kitsu_id))
    except httpx.HTTPStatusError as e:
        gone = e.response.status_code == 404
        return JSONResponse({"error": "Este anime ya no está en Kitsu" if gone else KITSU_DOWN})
    except (httpx.HTTPError, KeyError, ValueError) as e:
        log.warning("Ficha %s: %s", kitsu_id, e)
        return JSONResponse({"error": KITSU_DOWN}, status_code=502)
    total = card["episodes"]
    if card["status"] == "current" or not total:
        aired = await _aired_episodes(client, kitsu_id)
        total = aired or total
    state(request.app)
    entry = request.app.state.history.entry(kitsu_id)
    prog = summary(entry, total)
    return JSONResponse({**card, "episodes": total, "last_ep": entry.get("ep"), "progress": prog})


_relations: dict[str, tuple[float, list]] = {}
REL_ROLES = {"prequel": "Temporada anterior", "sequel": "Siguiente temporada",
             "parent_story": "Historia principal", "side_story": "Historia paralela",
             "spinoff": "Spin-off", "alternative_setting": "Versión alternativa",
             "alternative_version": "Versión alternativa", "full_story": "Historia completa",
             "summary": "Resumen", "other": "Relacionado"}  # fmt: skip


@router.get("/api/relations/{kitsu_id}")
async def api_relations(kitsu_id: str, request: Request) -> dict:
    """Otras temporadas y entradas de la franquicia (cada una es una ficha aparte)."""
    if not kitsu_id.isdigit():
        return {"items": []}
    hit = _relations.get(kitsu_id)
    if hit and hit[0] > time.time() - 86400:
        return {"items": hit[1]}
    client: httpx.AsyncClient = request.app.state.http
    try:
        r = await client.get(
            f"{KITSU}/anime/{kitsu_id}/media-relationships",
            params={
                "include": "destination",
                "page[limit]": 20,
                "fields[mediaRelationships]": "role,destination",
                "fields[anime]": "canonicalTitle,subtype,startDate,posterImage",
            },  # fmt: skip
            timeout=10,
        )
        r.raise_for_status()
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.info("Relaciones de %s: %s", kitsu_id, e)
        return {"items": []}
    items = relations_from(data)
    _relations[kitsu_id] = (time.time(), items)
    return {"items": items}


def relations_from(data: dict) -> list[dict]:
    anime = {x["id"]: x.get("attributes") or {} for x in data.get("included", [])
             if x.get("type") == "anime"}  # fmt: skip
    order = list(REL_ROLES)
    out = []
    for rel in data.get("data", []):
        dest = ((rel.get("relationships") or {}).get("destination") or {}).get("data") or {}
        role = (rel.get("attributes") or {}).get("role") or "other"
        if dest.get("type") != "anime" or dest.get("id") not in anime:
            continue
        a = anime[dest["id"]]
        out.append({"id": dest["id"], "title": a.get("canonicalTitle") or "",
                    "title_en": _card({"attributes": a})["title_en"],
                    "poster": _poster(a), "year": (a.get("startDate") or "")[:4],
                    "subtype": a.get("subtype") or "", "role": role,
                    "label": REL_ROLES.get(role, "Relacionado")})  # fmt: skip
    out.sort(key=lambda x: (order.index(x["role"]) if x["role"] in order else 99, x["year"]))
    return out


@router.get("/api/streams")
async def api_streams(request: Request, kitsu_id: str, ep: int | None = None) -> JSONResponse:
    from app import main as core

    try:
        meta = await kitsu.get_meta(request.app.state.http, kitsu_id)
    except httpx.HTTPError as e:
        log.warning("Torrents %s: %s", kitsu_id, e)
        return JSONResponse({"error": KITSU_DOWN}, status_code=502)
    if meta.is_movie:
        ep = None
    r = await core.ranked_for(request.app, meta, ep)
    prefs = settings(request.app).data
    auto = play_order(r, prefs, _untranslatable(request.app))
    ranked = list_order(r, prefs, _untranslatable(request.app))
    prober = request.app.state.prober
    checking = prober.in_flight
    return JSONResponse(
        {
            "streams": [stream_item(r, rel, it, it.infohash in checking) for rel, it in ranked],
            "auto": auto[0][1].infohash if auto else None,
            # Real-Debrid no dice de antemano qué funciona: se va probando uno a uno (10 por
            # minuto como mucho) y la app vuelve a pedir la lista mientras dure.
            "probing": core.campaign_key(meta, ep) in prober.active,
        }
    )


@router.get("/api/settings")
async def api_settings(request: Request) -> dict:
    tr = request.app.state.subs.translation
    names = [t.name for t in getattr(tr, "all_translators", tr.translators)]
    return {"settings": settings(request.app).data, "translators": names,
            "ai": request.app.state.ai.info()}  # fmt: skip


@router.post("/api/settings")
async def api_settings_save(request: Request) -> JSONResponse:
    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    data = settings(request.app).update(await _json(request))
    apply_settings(request.app)
    return JSONResponse({"settings": data})


@router.get("/api/history")
async def api_history(request: Request) -> dict:
    state(request.app)
    return {"items": [with_en(e) for e in request.app.state.history.recent()]}


@router.post("/api/history/remove")
async def api_history_remove(request: Request) -> JSONResponse:
    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    state(request.app)
    request.app.state.history.remove(str((await _json(request)).get("kitsu_id", "")))
    return JSONResponse({"items": [with_en(e) for e in request.app.state.history.recent()]})


@router.get("/api/progress")
async def api_progress_get(request: Request, kitsu_id: str, total: str = "") -> dict:
    state(request.app)
    tot = int(total) if total.isdigit() else None
    return {"progress": summary(request.app.state.history.entry(kitsu_id), tot)}


@router.post("/api/progress")
async def api_progress(request: Request) -> JSONResponse:
    """Marcar a mano: visto / no visto / "voy por el N" / reiniciar."""
    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    body = await _json(request)
    kitsu_id = str(body.get("kitsu_id", ""))
    ep = body.get("ep")
    ep = int(ep) if ep not in (None, "") else None
    if not kitsu_id.isdigit():
        return JSONResponse({"error": "falta kitsu_id"}, status_code=400)
    info = {k: body.get(k) for k in ("title", "poster", "total")}
    state(request.app)
    try:
        e = request.app.state.history.mark(kitsu_id, str(body.get("action", "")), ep, info)
    except ValueError:
        return JSONResponse({"error": "acción desconocida"}, status_code=400)
    if body.get("action") in ("watched", "upto"):
        watchlist(request.app).remove(kitsu_id)
    return JSONResponse({"progress": summary(e, info.get("total"))})


@router.get("/api/status")
async def api_status(request: Request) -> dict:
    st = state(request.app)
    out = asdict(st)
    tr = request.app.state.subs.translation
    if st.subs == "translating" and (prog := tr.progress.get(st.job_key)):
        out["progress"] = round(100 * prog[0] / max(1, prog[1]))
    out["ai"] = setup.ai_info(request.app)
    out["mpv"] = request.app.state.player.available
    return out


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except ValueError:
        return {}


@router.post("/api/warm")
async def api_warm(request: Request) -> JSONResponse:
    """Al abrir una ficha: con solo Real-Debrid, ir probando torrents del episodio que toca
    para que, cuando le des a "Ver", ya se sepa cuál va. Con TorBox no hace falta."""
    from app import main as core

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    body, app_ = await _json(request), request.app
    kitsu_id, ep = str(body.get("kitsu_id") or ""), body.get("ep")
    if not kitsu_id.isdigit() or not config.RD_TOKEN or app_.state.tb.active:
        return JSONResponse({"ok": False})
    if state(app_).stage in ("searching", "resolving") or app_.state.player.running:
        return JSONResponse({"ok": False})  # el cupo, para lo que esperas o estás viendo

    async def warm() -> None:
        try:
            meta = await kitsu.get_meta(app_.state.http, kitsu_id)
            await core.ranked_for(app_, meta, None if meta.is_movie else int(ep or 1))
        except (httpx.HTTPError, ValueError) as e:
            log.info("Preparar %s: %s", kitsu_id, e)

    core._spawn(warm())
    return JSONResponse({"ok": True})


@router.post("/api/play")
async def api_play(request: Request) -> JSONResponse:
    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    body = await _json(request)
    kitsu_id = str(body.get("kitsu_id") or "")
    ep = body.get("ep")
    ep = int(ep) if ep not in (None, "") else None
    if not kitsu_id.isdigit():
        return JSONResponse({"error": "falta kitsu_id"}, status_code=400)
    st = state(request.app)
    play_id = st.id + 1
    request.app.state.play = st = PlayState(
        id=play_id, stage="searching", kitsu_id=kitsu_id, ep=ep,
        text="Buscando el episodio…",
    )  # fmt: skip
    try:
        result = await _play(
            request.app, st, kitsu_id, ep, body.get("infohash"), bool(body.get("from_start"))
        )
    except Exception as e:
        log.exception("Reproducir falló")
        result = {"ok": False, "error": plain(e)}
    if not result.get("ok"):
        st.stage, st.text = "error", result.get("error", "No se pudo reproducir")
        return JSONResponse(result, status_code=200)
    return JSONResponse(result)


@dataclass
class Picked:
    meta: object
    title: str
    ep: int | None
    it: object
    url: object  # enlace directo (str o Resolved)
    job: object | None


async def pick_and_resolve(  # noqa: ANN201
    app_,
    st,
    kitsu_id: str,
    ep: int | None,
    chosen,
    alive=None,  # noqa: ANN001
) -> Picked:
    """Elige el torrent (el pedido o el mejor según las opciones), consigue el enlace directo
    del debrid y pone en marcha los subtítulos. Común al PC (MPV) y al iPad (VLC)."""
    from app import main as core

    meta = await kitsu.get_meta(app_.state.http, kitsu_id)
    if meta.is_movie:
        ep = None
    title = meta.titles[0] if meta.titles else kitsu_id
    st.title = shown({"title": title}) + (f" · Episodio {ep}" if ep is not None else "")
    r = await core.ranked_for(app_, meta, ep)
    if chosen:
        order = [(rel, it, True) for rel, it in r.ranked if it.infohash == chosen.lower()]
    else:
        order = r.ranked

    def order_of(last_resort: bool, pending: bool = False) -> list[tuple]:
        prefs, no = settings(app_).data, _untranslatable(app_)
        return play_order(r, prefs, no, last_resort=last_resort, pending=pending)

    if not order:
        raise PlayError("No encuentro este episodio. Si acaba de salir, suele tardar unas horas")

    st.stage = "resolving"
    picker = Picker(app_, r, ep, meta.season, st, alive or (lambda: True))
    if chosen:
        rel, it, _ = order[0]
        st.text, st.release = f"Preparando {rel.group or 'torrent'}…", it.title
        prober = app_.state.prober
        prober.user_busy += 1
        try:
            url = core._resolved.get((it.infohash, ep, meta.season))
            url = url or await picker.download(it.infohash)
        finally:
            prober.user_busy -= 1
    else:
        found = await picker.search(order_of, _prefetched.get((kitsu_id, ep)))
        rel, it, url = found.rel, found.it, found.url

    stremio_id = f"kitsu:{kitsu_id}:{ep}" if ep is not None else f"kitsu:{kitsu_id}"
    job = None
    if app_.state.subs.enabled:
        job = core._prepare_subs(
            app_, stremio_id, it.infohash, ep, meta.season, url, getattr(url, "filename", None)
        )
        if job is not None and ep is not None:
            core._spawn(prefetch_next(app_, meta, kitsu_id, ep, it.infohash, job))
    app_.state.history.save(
        kitsu_id,
        {"id": kitsu_id, "title": title, "ep": ep, "release": it.title,
         "poster": (await _poster_for(app_, kitsu_id)), "total": meta.episode_count},
    )  # fmt: skip
    watchlist(app_).remove(kitsu_id)  # ya está en "Seguir viendo"
    return Picked(meta, title, ep, it, url, job)


async def _play(app_, st: PlayState, kitsu_id: str, ep: int | None, chosen,  # noqa: ANN001
                from_start: bool = False, same_window: bool = False) -> dict:  # fmt: skip
    from app import main as core

    player: Player = app_.state.player
    if not player.available:
        return {"ok": False, "error": NO_MPV}
    try:
        p = await pick_and_resolve(
            app_, st, kitsu_id, ep, chosen, lambda: app_.state.play.id == st.id
        )
    except PlayError as e:
        return {"ok": False, "error": str(e)}
    ep, it, job = p.ep, p.it, p.job
    # Con audio en español no hace falta esperar subtítulos.
    st.paused = bool(job is not None and settings(app_)["wait_subs"] and not it.audio_es)
    hist: History = app_.state.history
    start = None if from_start else resume_at(hist.entry(kitsu_id), ep)
    st.start = start or 0.0
    loaded = same_window and player.running and await player.load(
        str(p.url), st.title, paused=st.paused, start=start
    )  # fmt: skip
    if not loaded:
        if same_window and not player.running:
            return {"ok": False, "error": "MPV se ha cerrado"}
        await player.play(str(p.url), st.title, paused=st.paused, start=start)
    if it.audio_es:
        core._spawn(player.select_spanish_audio())
    st.stage, st.text = "playing", "Reproduciendo en MPV"
    core._spawn(track_progress(app_, st, kitsu_id, ep))
    if ep is not None:
        core._spawn(watch_next(app_, st, kitsu_id, ep))
    if job is not None:
        st.job_key = job.key
        core._spawn(feed_subs(app_, st, job))
    else:
        st.subs = "none"
    return {"ok": True, "title": st.title, "release": it.title, "start": start}


async def track_progress(app_, st: PlayState, kitsu_id: str, ep: int | None) -> None:  # noqa: ANN001
    """Guarda por qué minuto vas mientras MPV está abierto (y al cerrarlo)."""
    player: Player = app_.state.player
    hist: History = app_.state.history
    pos = dur = 0.0
    saved = time.monotonic()
    await asyncio.sleep(3)
    while player.running and app_.state.play.id == st.id:
        if (got := await player.position()) is not None:
            pos, dur = got
            if pos >= 5 and time.monotonic() - saved >= TRACK_SAVE_S:
                try:
                    hist.set_pos(kitsu_id, ep, pos, dur)
                except OSError as e:  # fichero cogido: se guarda en la siguiente vuelta
                    log.warning("No pude guardar por dónde vas: %s", e)
                saved = time.monotonic()
        await asyncio.sleep(TRACK_POLL_S)
    if pos >= 5:
        done = hist.set_pos(kitsu_id, ep, pos, dur)
        log.info("Progreso %s ep %s: %.0f/%.0f s%s", kitsu_id, ep, pos, dur,
                 " (visto)" if done else "")  # fmt: skip


async def watch_next(app_, st: PlayState, kitsu_id: str, ep: int) -> None:  # noqa: ANN001
    """Cuando el siguiente episodio está preparado se lo ofrece a MPV (mpv/monfi-next.lua) y,
    si lo pide (al acabar o con la tecla), lo pone en la misma ventana."""
    player: Player = app_.state.player
    offered = False
    await asyncio.sleep(3)
    while player.running and app_.state.play.id == st.id:
        if not offered and _prefetched.get((kitsu_id, ep + 1)):
            await player.offer_next(ep + 1, bool(settings(app_)["auto_next"]))
            offered = True
        if offered and await player.wants_next():
            if app_.state.play.id != st.id:
                return
            new = PlayState(id=st.id + 1, stage="searching", kitsu_id=kitsu_id, ep=ep + 1)
            app_.state.play = new
            res = await _play(app_, new, kitsu_id, ep + 1, None, same_window=True)
            if not res.get("ok"):
                new.stage, new.text = "error", res.get("error", "No se pudo reproducir")
                await player.osd(f"MonfiAnime: {new.text}", 6000)
            return
        await asyncio.sleep(NEXT_POLL_S)


NEXT_POLL_S = 0.7
NEXT_WAITS = 30  # × 10 s
TRACK_POLL_S = 5
TRACK_SAVE_S = 15


# (kitsu_id, ep) → infohash con los subs ya preparados para cuando le des a "Ver".
_prefetched: dict[tuple[str, int], str] = {}


async def prefetch_next(app_, meta, kitsu_id: str, ep: int, infohash: str, job) -> None:  # noqa: ANN001
    """Mientras ves el ep N, deja listo el N+1: el torrent que elegiría "Ver" (si es del mismo
    release que el actual, ese), su enlace y sus subs (pista ES, sincronizados o traducción).
    Así con la IA lenta solo se espera la primera vez. Solo con lo que ya se sabe que funciona
    (⚡): nunca pone descargas en marcha. Empieza cuando acaban los subs del N."""
    from app import main as core

    nxt = ep + 1
    if (kitsu_id, nxt) in _prefetched or (meta.episode_count and nxt > meta.episode_count):
        return
    _prefetched[(kitsu_id, nxt)] = ""
    try:
        await asyncio.wait_for(job.done.wait(), 30 * 60)
        r = await core.ranked_for(app_, meta, nxt)

        def ready() -> list[tuple]:
            r.statuses.update(
                app_.state.store.get_many(
                    it.infohash for _, it in r.ranked if it.infohash not in r.statuses
                )
            )
            return [x for x in play_order(r, settings(app_).data, _untranslatable(app_)) if x[2]]

        order = ready()
        for _ in range(NEXT_WAITS):  # con solo Real-Debrid hay que esperar a los sondeos
            if order or not app_.state.prober.active:
                break
            await asyncio.sleep(10)
            order = ready()
        if not order:
            log.info("App: ep %d sin torrents listos (⚡) para preparar", nxt)
            return
        cur = app_.state.store.release(infohash)
        cur_rel = core.parse_release(cur[1]) if cur and cur[1] else None

        def same(x: tuple) -> bool:
            rel, it, _ = x
            if it.infohash == infohash:
                return True
            return bool(cur_rel) and (rel.group, rel.resolution) == (
                cur_rel.group,
                cur_rel.resolution,
            )

        rel, it, _ = next((x for x in order if same(x)), order[0])
        key = (it.infohash, nxt, meta.season)
        url = core._resolved.get(key)
        if url is None:
            url = await core._resolve_any(app_, it.infohash, nxt, meta.season)
            core._resolved.set(key, url)
        stremio_id = f"kitsu:{kitsu_id}:{nxt}"
        core._prepare_subs(
            app_, stremio_id, it.infohash, nxt, meta.season, url, getattr(url, "filename", None)
        )
        _prefetched[(kitsu_id, nxt)] = it.infohash
        log.info("App: ep %d preparado (%s %s)", nxt, rel.group, it.infohash[:8])
    except (TimeoutError, DebridError, httpx.HTTPError) as e:
        log.info("App: no pude preparar el ep %d: %s", nxt, e)
    finally:
        if not _prefetched.get((kitsu_id, nxt)):  # aún no ha salido o falló: otro día se reintenta
            _prefetched.pop((kitsu_id, nxt), None)


async def _poster_for(app_, kitsu_id: str) -> str:  # noqa: ANN001
    try:
        r = await app_.state.http.get(f"{KITSU}/anime/{kitsu_id}", timeout=5)
        return _poster((r.json().get("data") or {}).get("attributes") or {})
    except (httpx.HTTPError, ValueError):
        return ""


async def _wait(ev: asyncio.Event, timeout: float) -> None:
    try:
        await asyncio.wait_for(ev.wait(), timeout)
    except TimeoutError:
        pass


async def feed_subs(app_, st: PlayState, job) -> None:  # noqa: ANN001
    """Pone en MPV el mejor subtítulo español en cuanto está: el del vídeo, uno humano
    sincronizado o la traducción (avisando en pantalla mientras la IA traduce)."""
    player: Player = app_.state.player

    def current() -> bool:
        return app_.state.play.id == st.id

    try:
        await _feed(app_, st, job, current)
    finally:
        if st.paused and current():
            st.paused = False
            await player.resume()


async def _feed(app_, st: PlayState, job, current) -> None:  # noqa: ANN001
    subs = app_.state.subs
    player: Player = app_.state.player
    hint = " · espacio = ver ya" if st.paused else ""
    began = time.monotonic()

    async def waiting(ev: asyncio.Event, timeout: float, text) -> None:  # noqa: ANN001
        """Espera mostrando en MPV qué se está preparando (si arrancó en pausa)."""
        end = time.monotonic() + timeout
        while not ev.is_set() and time.monotonic() < end and current():
            if st.paused and await player.is_paused() is False:
                st.paused = False  # le diste al espacio: ya no se espera
            if st.paused and time.monotonic() - began > MAX_PAUSE_S:
                st.paused = False  # tarda demasiado: se empieza y entran en cuanto estén
                await player.resume()
                await player.osd(SLOW_SUBS, 6000)
            if st.paused:
                await player.osd(f"MonfiAnime: {text()}{hint}", 2500)
            try:
                await asyncio.wait_for(ev.wait(), 2)
            except TimeoutError:
                pass

    if st.paused:
        await player.osd(f"MonfiAnime: buscando subtítulos en español…{hint}", 3000)
    await _wait(job.searched, 30)
    if not current():
        return
    if subs.offers_embedded(job):
        st.subs = "embedded"
        if await player.select_spanish():
            return
        await waiting(
            job.embedded_done, 600, lambda: "sacando los subtítulos en español del vídeo…"
        )
        if current() and job.embedded:
            await player.add_sub(job.embedded, "Español (vídeo)")
        return
    if job.candidates:
        st.subs = "sync"
        await waiting(job.done, 180, lambda: "sincronizando los subtítulos en español…")
        best = job.best or job.candidates[0]
        path = job.sync_path(best) if job.sync_path(best).exists() else job.orig_path(best)
        if current() and path.exists():
            await player.add_sub(path, "Español")
            return
    if subs.offers_translation(job):
        st.subs = "translating"
        prog = subs.translation.progress

        def text() -> str:
            done, total = prog.get(job.key, (0, 0))
            pct = f" {round(100 * done / total)} %" if total else ""
            return f"traduciendo los subtítulos al español{pct}…"

        if not job.translate_done.is_set() and not st.paused:
            await asyncio.sleep(4)
            await player.osd(f"MonfiAnime: {text()}", 6000)
        if await _feed_live(app_, st, job, current, waiting, text):
            return
        if current() and job.translated:
            st.subs = "translated"
            await player.add_sub(job.translated, "Español (IA)")
            await player.osd("Subtítulos en español listos", 3000)
            return
    if current():
        st.subs = "none"


MAX_PAUSE_S = 90  # lo más que se espera en pausa a los subtítulos
SLOW_SUBS = "Los subtítulos en español tardan más de lo normal: entrarán en cuanto estén"
LIVE_LEAD_S = 150  # con esto por delante ya se puede empezar (se traduce mucho más rápido)


async def _feed_live(app_, st: PlayState, job, current, waiting, text) -> bool:  # noqa: ANN001
    """Traducción por partes: en cuanto están los primeros minutos se empieza a ver, y el
    resto se va añadiendo por detrás. False si no hizo falta (o no hay nada que poner)."""
    tr = app_.state.subs.translation
    player: Player = app_.state.player
    end = time.monotonic() + 1800
    ready = asyncio.Event()

    def live() -> tuple | None:
        return tr.live.get(job.key)

    async def watch() -> None:
        try:
            while not job.translate_done.is_set() and current():
                if (lv := live()) and lv[1] >= st.start + LIVE_LEAD_S:
                    break
                await _wait(job.translate_done, 0.5)
        finally:
            ready.set()

    task = asyncio.create_task(watch())
    await waiting(ready, 1800, text)
    task.cancel()
    lv = live()
    if job.translate_done.is_set() or lv is None or not current():
        return False
    path, shown = lv
    if not await player.add_sub(path, "Español (IA)"):
        return False
    if st.paused:
        st.paused = False
        await player.resume()
    while not job.translate_done.is_set() and current() and time.monotonic() < end:
        await _wait(job.translate_done, 6)
        if (lv := live()) and lv[1] > shown and not job.translate_done.is_set():
            shown = lv[1]
            await player.reload_sub(path)
    if current() and job.translated:
        try:
            path.write_bytes(job.translated.read_bytes())
            await player.reload_sub(path)
        except OSError as e:
            log.info("Subs %s: no pude completar la traducción en MPV: %s", job.key, e)
        st.subs = "translated"
        tr.live.pop(job.key, None)
    return True


# --- IA: encendida mientras la app está abierta -------------------------------------


@router.post("/api/ai/open")
async def ai_open(request: Request) -> JSONResponse:
    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    ai = request.app.state.ai
    ai.ping()
    uses_local = any(t.name == "local" for t in request.app.state.subs.translation.translators)
    installing = (setup.jobs.get("ai") or {}).get("state") == "running"
    if uses_local and ai.available and not installing and ai.state in ("off", "missing", "error"):
        from app import main as core

        core._spawn(ai.warm(request.app.state.http))
    return JSONResponse(setup.ai_info(request.app))


@router.post("/api/ai/ping")
async def ai_ping(request: Request) -> JSONResponse:
    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    request.app.state.ai.ping()
    return JSONResponse(setup.ai_info(request.app))


@router.post("/api/ai/close")
async def ai_close(request: Request) -> JSONResponse:
    """Llamada con sendBeacon al cerrar la ventana (sin cabeceras propias: token en el cuerpo)."""
    if (why := check_request(request, need_token=False)) is not None:
        return _deny(why)
    try:
        token = json.loads((await request.body()) or b"{}").get("token", "")
    except ValueError:
        token = ""
    if not secrets.compare_digest(str(token), TOKEN):
        return _deny("token")
    request.app.state.ai.app_closed()
    return JSONResponse({"ok": True})
