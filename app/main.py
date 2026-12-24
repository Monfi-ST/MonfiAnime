"""Addon de Stremio: manifest, streams (Nyaa), resolve (Real-Debrid) y subtítulos ES."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import parse_qs, urlencode

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)

from app import (
    config,
    discover,
    foryou,
    info,
    library,
    notice,
    remote,
    report,
    resumen,
    reto,
    setup,
    sync,
    updater,
    watchlist,
    webapp,
)
from app.ai import AIManager
from app.cache import TTLCache
from app.debrid.probe import Prober
from app.debrid.ratelimit import RateLimiter
from app.debrid.realdebrid import Blocked, Dead, NotCached, RDError, RealDebrid, Unavailable
from app.debrid.torbox import TorBox
from app.errors import plain
from app.history import Estimate, History
from app.meta import kitsu
from app.meta.kitsu import AnimeMeta
from app.parsing.release import (
    Release,
    SubsEs,
    has_title,
    is_other_entry,
    matches,
    parse_release,
)
from app.picker import RESULT
from app.probe_store import ProbeStatus, ProbeStore
from app.ranking import Pair, rank
from app.sources import nekobt, nyaa, torrentio
from app.sources.nyaa import NyaaItem
from app.subs import tools
from app.subs.manager import Job, SubsManager
from app.subs.opensubtitles import OpenSubtitles
from app.subs.translate import make_translators
from app.subs.translate.service import TranslationService

log = logging.getLogger("monfianime")

MANIFEST = {
    "id": "local.monfianime",
    "version": "0.2.0",
    "name": "MonfiAnime",
    "description": "Nyaa → Real-Debrid, con prioridad a subtítulos en español",
    "resources": ["stream", "subtitles"],
    "types": ["anime", "series", "movie"],
    "idPrefixes": ["kitsu", "tt"],
    "catalogs": [],
}

ACCOUNT_TIMEOUT = 2.0  # /stream no espera más que esto por la lista de la cuenta de RD

_resolved = TTLCache(ttl=30 * 60)
_STARTED = time.monotonic()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with httpx.AsyncClient(
        timeout=15, follow_redirects=True, headers={"User-Agent": config.USER_AGENT}
    ) as client:
        rd = RealDebrid(
            config.RD_TOKEN,
            client,
            limiter=RateLimiter(
                config.RD_REQUESTS_PER_MIN, burst=(config.RD_REQUESTS_PER_SEC, 1.0)
            ),
            add_limiter=RateLimiter(config.RD_ADDMAGNET_PER_MIN, burst=(2, 1.0)),
        )
        store = ProbeStore(config.PROBE_DB)
        store.purge_expired()
        prober = Prober(
            rd,
            store,
            config.PROBE_CONCURRENCY,
            config.PROBE_TARGET_CACHED,
            config.PROBE_MAX,
            inspect=lambda h, url: record_tracks(store, h, url),
            pace=RateLimiter(1, period=60 / max(1, config.RD_ADDMAGNET_PER_MIN - 3)),
        )
        app.state.http = client
        app.state.rd = rd
        app.state.tb = TorBox(config.TORBOX_API_KEY, client)
        _spawn(app.state.tb.check_account())
        app.state.store = store
        app.state.prober = prober
        ai = AIManager()
        ai.kill_orphan()
        ai.start_reaper()
        app.state.ai = ai
        translation = TranslationService(make_translators(client, ai))
        if translation.limited is not None:
            _spawn(_refresh_usage(translation))
        app.state.subs = SubsManager(
            client,
            OpenSubtitles(
                client,
                config.OPENSUBTITLES_API_KEY,
                config.OPENSUBTITLES_USER,
                config.OPENSUBTITLES_PASS,
            ),
            config.SUBS_DIR,
            translation,
            on_tracks=store.set_tracks,
        )
        webapp.apply_settings(app)
        if config.RD_TOKEN:
            prober.start()
        app.state.sync = sync.Sync(app)
        syncing = asyncio.create_task(app.state.sync.loop())
        _spawn(setup.resume(app))
        try:
            yield
        finally:
            syncing.cancel()
            with suppress(TimeoutError):  # lo último visto, antes de cerrar
                await asyncio.wait_for(app.state.sync.run(), 5)
            await prober.stop()
            await ai.close()


class UTF8JSONResponse(JSONResponse):
    media_type = "application/json; charset=utf-8"


app = FastAPI(title="MonfiAnime", lifespan=lifespan, default_response_class=UTF8JSONResponse)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def always_cors(request: Request, call_next):  # noqa: ANN001, ANN201
    # CORSMiddleware solo responde con CORS si llega Origin; Stremio no siempre lo envía.
    # La app (/, /api, /app) va SIN CORS: ninguna otra web puede leerla ni sacar su token.
    response = await call_next(request)
    if webapp.is_app_path(request.url.path):
        for h in ("access-control-allow-origin", "access-control-allow-credentials"):
            if h in response.headers:
                del response.headers[h]
    else:
        response.headers.setdefault("Access-Control-Allow-Origin", "*")
    return response


@app.middleware("http")
async def home_network_guard(request: Request, call_next):  # noqa: ANN001, ANN201
    # Puerto de casa (iPad): solo la app y su API, con el dispositivo emparejado.
    if remote.is_remote(request) and (deny := remote.guard(request)) is not None:
        return deny
    return await call_next(request)


def _human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


_FLAG = {SubsEs.VERIFIED: "🇪🇸✓ ", SubsEs.EXPLICIT: "🇪🇸 ", SubsEs.MULTI: "🌐 ", SubsEs.NONE: ""}
_SUBS_TXT = {
    SubsEs.VERIFIED: "🇪🇸✓ Subs ES en el vídeo (verificado)",
    SubsEs.EXPLICIT: "Subs ES (por título)",
    SubsEs.MULTI: "Multi-Subs (ES sin confirmar)",
    SubsEs.NONE: "Subs ES: desconocido",
}
_RD_MARK = {
    ProbeStatus.CACHED: "⚡ ",
    ProbeStatus.NOT_CACHED: "⏳ ",
    ProbeStatus.UNAVAILABLE: "⚠️ ",
    ProbeStatus.BLOCKED: "🚫 ",
    ProbeStatus.DEAD: "🚫 ",
}
_RD_TXT = {
    ProbeStatus.CACHED: " · ⚡ En caché de RD",
    ProbeStatus.NOT_CACHED: " · ⏳ No está en caché de RD",
    ProbeStatus.UNAVAILABLE: " · ⚠️ RD no puede servirlo ahora (error 19)",
    ProbeStatus.BLOCKED: "\n🚫 Bloqueado por Real-Debrid (error 35)",
    ProbeStatus.DEAD: "\n🚫 Torrent muerto",
}


def to_stream(
    rel: Release,
    item: NyaaItem,
    ep: int | None,
    season: int | None,
    status: ProbeStatus | None = None,
    stremio_id: str | None = None,
    estimate: Estimate | None = None,
    detail: str = "",
    provider: str = "rd",
    verified_no_es: bool = False,
) -> dict:
    """`detail`: motivo guardado del sondeo (para los 🚫 muertos: "No encuentro el ep…")."""
    res = f"{rel.resolution}p" if rel.resolution else "?"
    likely = status is None and estimate is not None and estimate.likely_blocked
    hint = f"\n❔ Probablemente bloqueado en RD ({estimate.why})" if likely and estimate else ""
    rd_txt = _RD_TXT.get(status, "")
    if status == ProbeStatus.DEAD and detail:
        rd_txt = f"\n🚫 {detail}"
    mark = "❔ " if likely else _RD_MARK.get(status, "")
    subs_txt = "Sin subs ES (verificado)" if verified_no_es else _SUBS_TXT[rel.subs_es]
    if provider == "tb" and status == ProbeStatus.CACHED:
        mark, rd_txt = "⚡TB ", " · ⚡ En caché de TorBox"
    info = " · ".join(
        x
        for x in (
            f"👥 {rel.group}" if rel.group else "",
            f"💾 {_human_size(item.size)}",
            f"👤 {item.seeders}",
            rel.codec or "",
            "📦 Pack" if rel.is_pack else "",
        )
        if x
    )
    # `k`: id de Stremio, para preparar los subtítulos de lo que se reproduce.
    params = urlencode(
        {k: v for k, v in (("ep", ep), ("s", season), ("k", stremio_id)) if v is not None}
    )
    # Solo `title`: stremio-core lo trata como alias de `description` y si llegan
    # los dos falla la deserialización ("duplicate field") y descarta TODA la respuesta.
    return {
        "name": f"{mark}{_FLAG[rel.subs_es]}{res}",
        "title": f"{item.title}\n{info}\n{subs_txt}{rd_txt}{hint}",
        "url": f"{config.BASE_URL}/resolve/{item.infohash}" + (f"?{params}" if params else ""),
        "behaviorHints": {"bingeGroup": f"monfianime|{rel.group or '?'}|{res}"},
    }


def parse_stremio_id(stremio_id: str) -> tuple[str, int | None] | None:
    """`kitsu:<id>[:<ep>]` → (id, ep). Otros prefijos → None."""
    parts = stremio_id.split(":")
    if parts[0] != "kitsu" or len(parts) < 2 or not parts[1].isdigit():
        return None
    ep = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else None
    return parts[1], ep


async def find_candidates(
    client: httpx.AsyncClient, meta: AnimeMeta, ep: int | None, budget: float | None = None
) -> list[Pair]:
    """`budget`: tope de espera para la paginación HTML de Nyaa (None = esperar todo)."""
    queries = nyaa.build_queries(list(meta.titles), ep, meta.season)
    neko_task = asyncio.ensure_future(nekobt.search(client, list(meta.titles), ep))
    tio_task = asyncio.ensure_future(torrentio.search(client, meta.kitsu_id, ep))
    items, markers = await asyncio.gather(
        nyaa.search_many(client, queries, budget), kitsu.get_sibling_markers(client, meta)
    )
    try:
        # Con prisa (/stream, "Ver"), nekoBT tiene un tope; lo que llegue tarde queda en su
        # caché para la siguiente vez (shield: no se cancela la petición).
        wait = None if budget is None else config.NEKOBT_WAIT
        neko = await asyncio.wait_for(asyncio.shield(neko_task), wait)
    except TimeoutError:
        log.info("nekoBT tarda: sigo sin él esta vez")
        neko = []
    try:
        tio = await asyncio.wait_for(asyncio.shield(tio_task), wait)
    except TimeoutError:
        log.info("Torrentio tarda: sigo sin él esta vez")
        tio = []
    # Repetidos: Nyaa antes que Torrentio, y nekoBT antes que los dos (trae los idiomas).
    merged = {it.infohash: it for it in tio}
    merged.update({it.infohash: it for it in items})
    for it in neko:
        if it.infohash not in merged or it.audio or it.subs:
            merged[it.infohash] = it
    items = list(merged.values())
    known = meta.known_numbers
    pairs = []
    other = 0
    bases = nyaa.bases(list(meta.titles))
    strangers = []
    for it in items:
        rel = parse_release(it.title, known)
        if not matches(rel, ep, meta.season) and not _vouched(it, rel, ep, meta.season):
            continue
        if is_other_entry(rel, markers):
            other += 1
            continue
        if it.source != "torrentio" and not has_title(it.title, bases):
            strangers.append(it.title)  # Torrentio busca por id: no hace falta
            continue
        pairs.append((rel, it))
    log.info(
        "%s %s ep=%s s=%s: %d queries, %d torrents (%d nekoBT, %d Torrentio), %d válidos"
        " (%d de otras)",
        meta.kitsu_id, meta.titles[0] if meta.titles else "?", ep, meta.season,
        len(queries), len(items), len(neko), len(tio), len(pairs), other,
    )  # fmt: skip
    if strangers:
        log.info("Con otro título: %d (p. ej. %s)", len(strangers), " | ".join(strangers[:4]))
    return pairs


def _vouched(it, rel, ep: int | None, season: int | None) -> bool:  # noqa: ANN001
    """Torrentio ya filtra por episodio: si nuestro parser no sabe leer el nombre (formatos
    de trackers no-anime, "Título [HDTV 1080p]"…) se le cree; si lo lee y dice que es otro
    episodio, otra temporada o un especial, no."""
    if it.source != "torrentio" or rel.is_special or rel.is_junk:
        return False
    if ep is None:
        return not rel.episodes
    no_season_clash = not rel.seasons or season is None or season in rel.seasons
    return not rel.episodes and no_season_clash


async def _account_cached(rd: RealDebrid) -> set[str]:
    """Hashes descargados en la cuenta (cuentan como CACHED sin sondear)."""
    if not config.RD_TOKEN:
        return set()
    try:
        return await asyncio.wait_for(rd.downloaded_hashes(), ACCOUNT_TIMEOUT)
    except (TimeoutError, RDError) as e:
        log.info("Lista de la cuenta de RD no disponible: %s", e or "timeout")
        return set()


def statuses_for(store: ProbeStore, pairs: list[Pair], account: set[str]) -> dict[str, ProbeStatus]:
    statuses = store.get_many(it.infohash for _, it in pairs)
    # Descargado en la cuenta = ⚡, salvo que ya sepamos que falla (35/19/muerto).
    for _, it in pairs:
        if it.infohash in account and statuses.get(it.infohash) in (None, ProbeStatus.NOT_CACHED):
            statuses[it.infohash] = ProbeStatus.CACHED
    # Rechazado al añadirlo, pero ahora está descargado en la cuenta (p. ej. lo has visto en
    # Stremio): ya funciona. Si lo que falló fue pedir el enlace, se queda bloqueado.
    blocked = [h for h in account if statuses.get(h) == ProbeStatus.BLOCKED]
    for h, detail in store.details(blocked).items():
        if "addMagnet" in detail:
            store.set(h, ProbeStatus.CACHED)
            statuses[h] = ProbeStatus.CACHED
    return statuses


async def with_torbox(tb: TorBox, pairs: list[Pair], statuses: dict[str, ProbeStatus]) -> set[str]:
    """Lo que no se puede reproducir ya en RD pero está en caché en TorBox cuenta como ⚡
    (proveedor TorBox): no se sondea en RD y cuenta para el objetivo de las campañas."""
    hits = await _tb_cached(tb, [it.infohash for _, it in pairs])
    via_tb = {h for h in hits if statuses.get(h) != ProbeStatus.CACHED}
    for h in via_tb:
        statuses[h] = ProbeStatus.CACHED
    return via_tb


async def record_tracks(store: ProbeStore, infohash: str, url: str) -> None:
    """Pistas reales del vídeo (ffprobe solo lee la cabecera: 1-3 s) → caché `tracks`."""
    if infohash.lower() in store.tracks([infohash]):
        return
    streams = await asyncio.to_thread(tools.probe_streams, url)
    has_es, langs = tools.es_summary(streams)
    store.set_tracks(infohash, has_es, langs)
    log.info("Pistas %s: %s (%s)", infohash[:8], "ES ✓" if has_es else "sin ES", ",".join(langs))


def apply_verified_tracks(store: ProbeStore, pairs: list[Pair]) -> tuple[list[Pair], set[str]]:
    """Pistas comprobadas mandan sobre el título: con ES → 🇪🇸✓; "Multi-Subs" sin ES → sin ES.
    Un "Sub Español" del título sin pista ES se deja (puede ir incrustado en la imagen).
    Devuelve los pares y los hashes verificados sin ES."""
    known = store.tracks(it.infohash for _, it in pairs)
    out, no_es = [], set()
    for rel, it in pairs:
        has_es = known.get(it.infohash.lower())
        if has_es is None and it.subs:  # nekoBT: idiomas del mediainfo
            has_es = any(s.startswith("es") for s in it.subs)
        if has_es:
            rel = replace(rel, subs_es=SubsEs.VERIFIED)
        elif has_es is False and rel.subs_es < SubsEs.EXPLICIT:
            rel = replace(rel, subs_es=SubsEs.NONE)
            no_es.add(it.infohash)
        out.append((rel, it))
    return out, no_es


VERIFY_TB_MAX = 8  # ⚡TB por episodio a los que se les miran las pistas


def _restart_tb_verify(
    app_: FastAPI, meta: AnimeMeta, ep: int | None, ranked: list[Pair], via_tb: set[str]
) -> None:
    """Una sola campaña de verificación a la vez: la del último episodio abierto."""
    key = campaign_key(meta, ep)
    task: asyncio.Task | None = getattr(app_.state, "tb_verify", None)
    if task is not None and not task.done():
        if getattr(task, "key", None) == key:
            return
        task.cancel()
    todo = [it.infohash for _, it in ranked if it.infohash in via_tb]
    if not todo:
        return
    task = asyncio.create_task(verify_tb_tracks(app_, meta, ep, todo))
    task.key = key  # type: ignore[attr-defined]
    app_.state.tb_verify = task
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def verify_tb_tracks(app_: FastAPI, meta: AnimeMeta, ep: int | None, todo: list[str]) -> None:
    """Mira las pistas de los mejores ⚡TB (en orden de ranking) sin pistas conocidas. Baja
    prioridad: espera mientras hay un /resolve en curso. TorBox borra lo que añade."""
    store: ProbeStore = app_.state.store
    tb: TorBox = app_.state.tb
    prober: Prober = app_.state.prober
    known = store.tracks(todo)
    todo = [h for h in todo if h not in known][:VERIFY_TB_MAX]
    for h in todo:
        while prober.user_busy:
            await asyncio.sleep(0.5)
        if not tb.active:
            return
        try:
            await tb.inspect(h, ep, meta.season, lambda url, h=h: record_tracks(store, h, url))
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - verificación opcional
            log.info("Pistas %s (TorBox): no se pudieron leer: %s", h[:8], e)


def campaign_key(meta: AnimeMeta, ep: int | None) -> str:
    return f"{meta.kitsu_id}:{ep}"


def estimates_for(
    store: ProbeStore, meta: AnimeMeta, pairs: list[Pair], statuses: dict[str, ProbeStatus]
) -> tuple[History, dict[str, Estimate]]:
    """Guarda el nombre de cada candidato (para el historial) y estima los no sondeados."""
    store.remember(
        (it.infohash, meta.kitsu_id, it.title, rel.group, rel.source) for rel, it in pairs
    )
    hist = History(store.history(), meta.kitsu_id)
    estimates = {
        it.infohash: hist.estimate(rel) for rel, it in pairs if it.infohash not in statuses
    }
    return hist, estimates


def interleave(pref: list, chance: list, key: Callable[[Any], str]) -> list:
    """Uno de lo que prefieres, uno de lo que más pinta tiene de funcionar, y así. Si lo que
    prefieres está bloqueado, enseguida aparece algo que va, y al revés no se pierde."""
    out, seen = [], set()
    for pair in zip(pref, chance, strict=True):
        for x in pair:
            if key(x) not in seen:
                seen.add(key(x))
                out.append(x)
    return out


def probe_order(
    ranked: list[Pair], hist: History | None, estimates: Mapping[str, Estimate]
) -> list[Pair]:
    """Primero lo más probable de salir ⚡; en un anime hostil (RD bloquea >90 %), lo menos
    típico (grupos/fuentes que no han fallado aquí, raws, resoluciones bajas)."""
    if hist is None:
        return ranked
    idx = {it.infohash: i for i, (_, it) in enumerate(ranked)}
    if hist.hostile:
        return sorted(ranked, key=lambda p: (*hist.atypical_key(p[0]), idx[p[1].infohash]))
    none = Estimate(0.0, 0.0, False, "")

    def est(p: Pair) -> Estimate:
        return estimates.get(p[1].infohash, none)

    good = [p for p in ranked if not est(p).likely_blocked]
    chance = sorted(good, key=lambda p: (-est(p).p_cached, idx[p[1].infohash]))
    # Con idioma o calidad por encima (`ranked`) y con más opciones de ir, a medias.
    return interleave(chance, good, lambda p: p[1].infohash) + sorted(
        (p for p in ranked if est(p).likely_blocked), key=lambda p: -est(p).p_cached
    )


def schedule_probes(
    prober: Prober,
    meta: AnimeMeta,
    ranked: list[Pair],
    statuses: dict[str, ProbeStatus],
    ep: int | None,
    priority: int = Prober.PRIORITY_CURRENT,
    hist: History | None = None,
    estimates: Mapping[str, Estimate] | None = None,
) -> bool:
    ordered = probe_order(ranked, hist, estimates or {})
    return prober.enqueue_campaign(
        campaign_key(meta, ep),
        [it.infohash for _, it in ordered],
        statuses,
        ep,
        meta.season,
        priority,
        # Lo que casi seguro está bloqueado no gasta cupo si ya hay bastantes que funcionan.
        must=frozenset(
            it.infohash
            for rel, it in ranked
            if rel.subs_es >= SubsEs.EXPLICIT
            and not (
                estimates and it.infohash in estimates and estimates[it.infohash].likely_blocked
            )
        ),
    )


_tasks: set[asyncio.Task] = set()


def _spawn(coro: Coroutine[Any, Any, None]) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)  # referencia fuerte hasta que termine
    task.add_done_callback(_tasks.discard)


async def prefetch_next(app_: FastAPI, meta: AnimeMeta, ep: int) -> None:
    """Sondea los mejores del episodio siguiente (y deja su búsqueda en caché)."""
    nxt = ep + 1
    if meta.episode_count is not None and nxt > meta.episode_count:
        return
    try:
        pairs = await find_candidates(app_.state.http, meta, nxt)
        account = await _account_cached(app_.state.rd)
        statuses = statuses_for(app_.state.store, pairs, account)
        await with_torbox(app_.state.tb, pairs, statuses)
        hist, estimates = estimates_for(app_.state.store, meta, pairs, statuses)
        queued = schedule_probes(
            app_.state.prober,
            meta,
            rank(pairs, statuses, estimates),
            statuses,
            nxt,
            Prober.PRIORITY_PREFETCH,
            hist=hist,
            estimates=estimates,
        )
        log.info(
            "Prefetch ep %d: campaña de sondeo %s", nxt, "encolada" if queued else "no hace falta"
        )
    except Exception:
        log.exception("Prefetch del ep %d falló", nxt)


@app.get("/manifest.json")
async def manifest() -> dict:
    return MANIFEST


async def _refresh_usage(translation: TranslationService) -> None:
    await translation.refresh()


@app.get("/health")
async def health(request: Request) -> dict:
    prober: Prober = request.app.state.prober
    tr: TranslationService = request.app.state.subs.translation
    usage = tr.usage
    return {
        "status": "ok",
        "version": MANIFEST["version"],
        "uptime_s": round(time.monotonic() - _STARTED),
        "rd_token": bool(config.RD_TOKEN),
        "torbox": request.app.state.tb.active,
        "probe_campaigns": prober.size,
        "probes_paused_s": max(0, round(prober.paused_until - time.monotonic())),
        "translator": tr.name,
        "ai": request.app.state.ai.info(),
        "nyaa_paused_s": round(nyaa.pause_left()),
        "translate_chars_used": usage.used if usage else None,
        "translate_chars_limit": usage.limit if usage else None,
        "translate_chars_left": usage.left if usage else None,
    }


@dataclass
class Ranked:
    meta: AnimeMeta
    ep: int | None
    ranked: list[Pair]
    statuses: dict[str, ProbeStatus]
    via_tb: set[str]
    no_es: set[str]
    estimates: dict[str, Estimate]
    details: dict[str, str] = field(default_factory=dict)


async def ranked_for(app_: FastAPI, meta: AnimeMeta, ep: int | None) -> Ranked:
    """Candidatos de Nyaa ordenados, con lo que se sabe de cada uno; lanza en segundo plano
    los sondeos, el prefetch del ep siguiente y la verificación de pistas en TorBox."""
    state = app_.state
    pairs, account = await asyncio.gather(
        find_candidates(state.http, meta, ep, config.NYAA_PAGINATION_BUDGET),
        _account_cached(state.rd),
    )
    statuses = statuses_for(state.store, pairs, account)
    via_tb = await with_torbox(state.tb, pairs, statuses)
    pairs, no_es = apply_verified_tracks(state.store, pairs)
    hist, estimates = estimates_for(state.store, meta, pairs, statuses)
    ranked = rank(pairs, statuses, estimates, hide_unplayable=config.HIDE_UNPLAYABLE)
    details = state.store.details(
        it.infohash for _, it in ranked if statuses.get(it.infohash) == ProbeStatus.DEAD
    )

    # Solo se encolan: los sondeos y el prefetch corren aparte y nadie espera por ellos.
    # (No BackgroundTasks: retendrían la conexión keep-alive hasta terminar.)
    if config.RD_TOKEN:
        # Lo que abres manda: se cancelan las campañas de otros animes/episodios.
        # Ventana N-1..N+1: al abrir el reproductor, Stremio pide /stream del ep N+1 (siguiente
        # episodio) y eso no debe cancelar la campaña del N; solo cambia cuál va primero.
        window = [ep] if ep is None else [e for e in (ep - 1, ep, ep + 1) if e >= 1]
        state.prober.set_focus(
            {campaign_key(meta, e) for e in window}, current=campaign_key(meta, ep)
        )
        schedule_probes(state.prober, meta, ranked, statuses, ep, hist=hist, estimates=estimates)
        if ep is not None:
            _spawn(prefetch_next(app_, meta, ep))
    _restart_tb_verify(app_, meta, ep, ranked, via_tb)
    return Ranked(meta, ep, ranked, statuses, via_tb, no_es, estimates, details)


@app.get("/stream/{type_}/{stremio_id}.json")
async def stream(type_: str, stremio_id: str, request: Request) -> dict:
    parsed = parse_stremio_id(stremio_id)
    if parsed is None:  # tt… llega en F2 (mapeo imdb → kitsu)
        return {"streams": []}
    kitsu_id, ep = parsed
    try:
        meta = await kitsu.get_meta(request.app.state.http, kitsu_id)
    except httpx.HTTPError as e:
        log.warning("Kitsu falló para %s: %s", kitsu_id, e)
        return {"streams": []}
    if meta.is_movie:
        ep = None
    r = await ranked_for(request.app, meta, ep)
    return {
        "streams": [
            to_stream(
                rel,
                it,
                ep,
                meta.season,
                r.statuses.get(it.infohash),
                stremio_id,
                r.estimates.get(it.infohash),
                r.details.get(it.infohash, ""),
                "tb" if it.infohash in r.via_tb else "rd",
                it.infohash in r.no_es,
            )
            for rel, it in r.ranked
        ]
    }


_RD_CANT = {ProbeStatus.BLOCKED, ProbeStatus.DEAD, ProbeStatus.NOT_CACHED, ProbeStatus.UNAVAILABLE}


@app.api_route("/resolve/{infohash}", methods=["GET", "HEAD"], response_model=None)
async def resolve(
    infohash: str,
    request: Request,
    ep: int | None = None,
    s: int | None = None,
    k: str | None = None,
) -> RedirectResponse | PlainTextResponse:
    tb: TorBox = request.app.state.tb
    if not config.RD_TOKEN and not tb.active:
        msg = "Falta RD_TOKEN en .env"
        return await _notice_or(notice.Notice("Falta el token de Real-Debrid", msg), msg, 500)
    infohash = infohash.lower()
    key = (infohash, ep, s)
    url = _resolved.get(key)
    if url is None:
        prober: Prober = request.app.state.prober
        prober.user_busy += 1
        try:
            url = await _resolve_any(request.app, infohash, ep, s)
        except RDError as e:
            log.warning("resolve %s ep=%s: %s", infohash, ep, e)
            return await _notice_or(notice.for_error(e), str(e), e.status_code)
        finally:
            prober.user_busy -= 1
        _resolved.set(key, url)
    if k and request.app.state.subs.enabled:
        job = _prepare_subs(request.app, k, infohash, ep, s, url, getattr(url, "filename", None))
        if job is not None and ep is not None:
            _spawn(prefetch_subs(request.app, k, infohash, ep, s, job))
    return RedirectResponse(url, status_code=302)


async def _tb_cached(tb: TorBox, hashes: list[str], timeout: float = 2.0) -> set[str]:
    """Hashes en caché en TorBox; si TorBox falla o tarda, ninguno (se sigue solo con RD)."""
    if not tb.active or not hashes:
        return set()
    try:
        return set(await asyncio.wait_for(tb.cached(hashes), timeout))
    except (TimeoutError, RDError) as e:
        log.warning("TorBox checkcached falló: %s", e)
        return set()


async def _resolve_any(
    app_: FastAPI, infohash: str, ep: int | None, s: int | None, retry: bool = False
) -> str:
    """RD primero; si RD lo bloquea (o se sabe que no puede ahora) y TorBox lo tiene, TorBox.
    Si fallan los dos, el error de RD (o el NotCached de TorBox, con su %). `retry`: aunque
    conste como bloqueado, se vuelve a preguntar a RD (lo has elegido a mano)."""
    rd: RealDebrid = app_.state.rd
    tb: TorBox = app_.state.tb
    store: ProbeStore = app_.state.store
    known = store.get(infohash)
    in_tb = infohash in await _tb_cached(tb, [infohash])

    async def via_tb(rd_error: RDError) -> str:
        try:
            url = await tb.resolve(infohash, ep, s)
        except NotCached:
            raise  # TorBox lo está descargando: el aviso con su % es lo más útil
        except RDError as e:
            log.warning("resolve %s ep=%s: TorBox también falla: %s", infohash, ep, e)
            raise rd_error from e
        log.info("resolve %s ep=%s: TorBox (%s en RD)", infohash, ep, known or rd_error)
        return url

    if not config.RD_TOKEN:
        return await via_tb(RDError("Falta RD_TOKEN en .env", 500))
    # RD no puede ahora (🚫/⏳/⚠️ conocido) y TorBox lo tiene: directo, sin gastar addMagnet.
    if known in _RD_CANT and in_tb:
        return await via_tb(RDError(f"RD: {known.value}"))
    if known in (ProbeStatus.BLOCKED, ProbeStatus.DEAD) and not retry:
        detail = store.details([infohash]).get(infohash, "")
        log.info("resolve %s ep=%s: ya conocido como %s", infohash, ep, known.value)
        err: RDError = Blocked(detail) if known == ProbeStatus.BLOCKED else Dead(detail)
        if tb.active:  # bloqueado en RD: TorBox es la única opción (aunque tenga que descargar)
            return await via_tb(err)
        raise err
    try:
        url = await rd.resolve(infohash, ep, s)
    except (Blocked, Dead, NotCached, Unavailable) as e:
        store.set(infohash, RESULT[type(e)], str(e))
        if tb.active and (in_tb or isinstance(e, (Blocked, Dead))):
            return await via_tb(e)
        raise
    store.set(infohash, ProbeStatus.CACHED)
    return url


async def _notice_or(
    n: notice.Notice, text: str, status_code: int
) -> RedirectResponse | PlainTextResponse:
    """Stremio se queda cargando ante un error HTTP: mejor un vídeo corto con el motivo.
    Si ffmpeg falla, el error de siempre."""
    path = await notice.video_for(n)
    if path is None:
        return PlainTextResponse(text, status_code=status_code)
    return RedirectResponse(f"{config.BASE_URL}/notice/{path.stem}.mp4", status_code=302)


@app.get("/notice/{name}.mp4", response_model=None)
async def notice_file(name: str) -> FileResponse | PlainTextResponse:
    path = config.NOTICE_DIR / f"{name}.mp4"
    if not re.fullmatch(r"[0-9a-f]{16}", name) or not path.exists():
        return PlainTextResponse("Aviso no encontrado", status_code=404)
    return FileResponse(path, media_type="video/mp4")


def _prepare_subs(
    app_: FastAPI,
    stremio_id: str,
    infohash: str,
    ep: int | None,
    s: int | None,
    url: str,
    filename: str | None = None,
) -> Job | None:
    """Empieza a buscar y sincronizar los subs ES mientras arranca el vídeo."""
    if (parsed := parse_stremio_id(stremio_id)) is None:
        return None
    return app_.state.subs.prepare(
        stremio_id,
        lambda: kitsu.get_meta(app_.state.http, parsed[0]),
        infohash,
        ep,
        s,
        url,
        filename,
    )


_subs_prefetched: set[tuple[str, int]] = set()


async def prefetch_subs(
    app_: FastAPI, stremio_id: str, infohash: str, ep: int, s: int | None, job: Job
) -> None:
    """Viendo el ep N de un release, prepara los subs del N+1 del mismo release (mismo grupo
    y resolución, o el mismo pack): enlace, pistas (ES incluida o referencia EN) y traducción
    si hace falta. Baja prioridad: empieza cuando acaba el trabajo de subs del N, y la
    extracción con ffmpeg va de una en una."""
    nxt = ep + 1
    if (parsed := parse_stremio_id(stremio_id)) is None or (infohash, nxt) in _subs_prefetched:
        return
    _subs_prefetched.add((infohash, nxt))
    store: ProbeStore = app_.state.store
    try:
        meta = await kitsu.get_meta(app_.state.http, parsed[0])
        if meta.episode_count is not None and nxt > meta.episode_count:
            return
        known = store.release(infohash)
        if known is None or not known[1]:
            return
        cur = parse_release(known[1])
        await asyncio.wait_for(job.done.wait(), 15 * 60)
        pairs = await find_candidates(app_.state.http, meta, nxt)
        statuses = statuses_for(store, pairs, await _account_cached(app_.state.rd))
        await with_torbox(app_.state.tb, pairs, statuses)
        # El mismo orden que /stream: Stremio pasa al primero con el mismo bingeGroup.
        pairs, _ = apply_verified_tracks(store, pairs)
        _, estimates = estimates_for(store, meta, pairs, statuses)
        target = next_release(cur, infohash, rank(pairs, statuses, estimates), statuses)
        if target is None:
            log.info(
                "Subs ep %d: no hay ⚡ del mismo release (%s %sp)", nxt, cur.group, cur.resolution
            )
            return
        key = (target, nxt, s)
        url = _resolved.get(key)
        if url is None:
            url = await _resolve_any(app_, target, nxt, s)
            _resolved.set(key, url)
        log.info("Subs ep %d: preparo los del mismo release (%s)", nxt, target[:8])
        app_.state.subs.prepare(
            f"kitsu:{parsed[0]}:{nxt}", meta, target, nxt, s, url, getattr(url, "filename", None)
        )
    except (TimeoutError, RDError, httpx.HTTPError) as e:
        log.info("Subs ep %d: prefetch no posible: %s", nxt, e)


def next_release(
    cur: Release, infohash: str, ranked: list[Pair], statuses: Mapping[str, ProbeStatus]
) -> str | None:
    """El ep siguiente del mismo release, solo si es ⚡ (no se ponen descargas en marcha)."""
    playable = [it for _, it in ranked if statuses.get(it.infohash) == ProbeStatus.CACHED]
    if cur.is_pack and any(it.infohash == infohash for it in playable):
        return infohash
    group = (cur.group or "").lower()
    for rel, it in ranked:
        if it in playable and group and (rel.group or "").lower() == group:
            if rel.resolution == cur.resolution and not rel.is_pack:
                return it.infohash
    return None


def _sub(job: Job, name: str, label: str) -> dict:
    return {
        "id": f"monfianime-{job.key}-{name}",
        "lang": "spa",
        "label": label,
        "url": f"{config.BASE_URL}/subfile/{job.key}/{name}.srt",
    }


@app.get("/subtitles/{type_}/{stremio_id}.json")
@app.get("/subtitles/{type_}/{stremio_id}/{extra:path}")
async def subtitles(type_: str, stremio_id: str, request: Request, extra: str = "") -> dict:
    """Stremio manda `filename`, `videoSize` y `videoHash` en `extra` (cuando los conoce)."""
    args = {k: v[0] for k, v in parse_qs(extra.removesuffix(".json")).items()}
    subs: SubsManager = request.app.state.subs
    job = subs.job_for(stremio_id, args.get("filename"))
    log.info(
        "/subtitles %s filename=%s → %s", stremio_id, args.get("filename"), job.key if job else "-"
    )
    if job is None:
        return {"subtitles": []}
    try:
        await asyncio.wait_for(job.searched.wait(), config.SUBS_SEARCH_WAIT)
    except TimeoutError:
        return {"subtitles": []}
    out = []
    # La pista española del propio vídeo va primero (encaja seguro); sin ella y sin sub
    # humano, la traducción de la inglesa; los de OpenSubtitles, detrás.
    if subs.offers_embedded(job):
        out.append(_sub(job, "embedded", "ES incluido en el vídeo"))
    if subs.offers_translation(job):
        out.append(_sub(job, "translated", "ES (traducido de EN)"))
    if not job.candidates:
        return {"subtitles": out, "cacheMaxAge": 0}
    if not (job.done.is_set() and not (job.best and job.sync_path(job.best).exists())):
        out.append(_sub(job, "sync", "ES sincronizado"))
    for i, c in enumerate(job.candidates[:3]):
        out.append(_sub(job, f"{c.source}-{c.id}", f"ES original{f' {i + 1}' if i else ''}"))
    return {"subtitles": out, "cacheMaxAge": 0}


_SRT = "application/x-subrip; charset=utf-8"


@app.get("/subfile/{key}/{name}.srt", response_model=None)
async def subfile(
    key: str, name: str, request: Request
) -> FileResponse | PlainTextResponse | StreamingResponse:
    subs: SubsManager = request.app.state.subs
    job = subs.jobs.get(key)
    if job is None:
        return PlainTextResponse("Subtítulo no encontrado", status_code=404)
    if name == "sync":
        # El proxy de subtítulos de Stremio (needle en server.js) aborta si las cabeceras
        # tardan más de 10 s, pero no limita la lectura: cabeceras ya, cuerpo cuando esté.
        return StreamingResponse(_sync_body(subs, job), media_type=_SRT)
    if name == "embedded":
        if not subs.offers_embedded(job):
            return PlainTextResponse("Pista no disponible", status_code=404)
        return StreamingResponse(_embedded_body(job), media_type=_SRT)
    if name == "translated":
        if not subs.offers_translation(job):
            return PlainTextResponse("Traducción no disponible", status_code=404)
        return StreamingResponse(_translated_body(job), media_type=_SRT)
    cand = job.find(name)
    path = await subs.ensure_orig(job, cand) if cand else None
    if path is None:
        return PlainTextResponse("Subtítulo no disponible", status_code=404)
    return FileResponse(path, media_type=_SRT)


async def _sync_body(subs: SubsManager, job: Job) -> AsyncIterator[bytes]:
    """El sincronizado si alass acaba en SUBS_SYNC_WAIT; si no, el original."""
    started = time.monotonic()
    try:
        await asyncio.wait_for(job.done.wait(), config.SUBS_SYNC_WAIT)
    except TimeoutError:
        pass
    waited = time.monotonic() - started
    best = job.best
    if best and job.sync_path(best).exists():
        log.info("Subs %s: sirvo el sincronizado (esperé %.1f s)", job.key, waited)
        yield job.sync_path(best).read_bytes()
        return
    log.info("Subs %s: sincronizado no listo tras %.1f s; sirvo el original", job.key, waited)
    cand = best or (job.candidates[0] if job.candidates else None)
    if cand and (path := await subs.ensure_orig(job, cand)):
        yield path.read_bytes()


async def _embedded_body(job: Job) -> AsyncIterator[bytes]:
    """Cabeceras ya, cuerpo al extraer la pista (máx. SUBS_SYNC_WAIT; con ffmpeg lee el vídeo)."""
    try:
        await asyncio.wait_for(job.embedded_done.wait(), config.SUBS_SYNC_WAIT)
    except TimeoutError:
        pass
    if job.embedded and job.embedded.exists():
        yield job.embedded.read_bytes()
    else:
        log.info("Subs %s: pista ES incluida no lista; cuerpo vacío", job.key)


async def _translated_body(job: Job) -> AsyncIterator[bytes]:
    """Igual que el sincronizado: cabeceras ya, cuerpo al terminar (máx. SUBS_SYNC_WAIT)."""
    try:
        await asyncio.wait_for(job.translate_done.wait(), config.SUBS_TRANSLATE_WAIT)
    except TimeoutError:
        pass
    if job.translated and job.translated.exists():
        log.info("Subs %s: sirvo la traducción", job.key)
        yield job.translated.read_bytes()
    else:
        log.info("Subs %s: traducción no lista o fallida; cuerpo vacío", job.key)


app.include_router(webapp.router)
app.include_router(setup.router)
app.include_router(discover.router)
app.include_router(info.router)
app.include_router(watchlist.router)
app.include_router(sync.router)
app.include_router(library.router)
app.include_router(foryou.router)
app.include_router(reto.router)
app.include_router(resumen.router)
app.include_router(report.router)
app.include_router(updater.router)
app.include_router(remote.router)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception) -> JSONResponse:
    log.exception("Error no controlado en %s", request.url.path)
    text = plain(exc) if webapp.is_app_path(request.url.path) else str(exc)
    return JSONResponse({"error": text}, status_code=500)
