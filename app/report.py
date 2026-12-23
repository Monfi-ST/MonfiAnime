""" "Algo falla": mira qué va mal, lo dice en cristiano y prepara un informe para pegárselo a
quien te ayude. El informe nunca lleva claves, enlaces de tu debrid, correos ni tu nombre.
"""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import time
from collections import deque
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.errors import plain

log = logging.getLogger("monfianime.report")
router = APIRouter()
MAX_CHARS = 12000  # que quepa pegado en un chat
CLIENT_PER_MIN = 10
_client_at: deque[float] = deque(maxlen=CLIENT_PER_MIN)

_SECRET_NAMES = re.compile(r"TOKEN|KEY|PASS|SECRET|USER$", re.I)
_CLEAN = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<correo>"),
    (re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+|/home/|/Users/)[^\\/\s\"']+"), r"\1<usuario>"),
    (re.compile(r"(?i)\b(bearer|authorization:?|apikey|token=|code=|key=)\s*[^&\s\"',]+"),
     r"\1 ***"),
    # Enlaces: vale con saber a qué servidor se llamó.
    (re.compile(r"(https?://[^/\s\"'?]+)(/[^\s\"'?]*)?(\?[^\s\"']*)?"),
     lambda m: m[1] + _short(m[2] or "")),
    (re.compile(r"\b(?!127\.0\.0\.1\b)\d{1,3}(?:\.\d{1,3}){3}\b"), "<ip>"),
]  # fmt: skip


def _short(path: str) -> str:
    return path if len(path) <= 40 and not re.search(r"[A-Za-z0-9_-]{16,}", path) else "/…"


def clean(text: str) -> str:
    """Quita cualquier clave guardada y lo que identifique a alguien."""
    for k, v in os.environ.items():
        if _SECRET_NAMES.search(k) and len(v.strip()) >= 5:
            text = text.replace(v.strip(), "***")
    for rx, to in _CLEAN:
        text = rx.sub(to, text)
    home = Path.home().name
    if len(home) >= 3:
        text = re.sub(rf"\b{re.escape(home)}\b", "<usuario>", text, flags=re.I)
    return text


def log_tail(path: Path, size: int = 400_000) -> list[str]:
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - size))
            return f.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return []


_NOISE = re.compile(r"HTTP Request:|/api/(ai/ping|status|progress|streams)|GET /app/")


def pick_lines(lines: list[str]) -> tuple[list[str], list[str]]:
    """(problemas con su detalle, lo último que pasó)."""
    bad: list[str] = []
    keep = False
    for ln in lines:
        head = re.match(r"\d{4}-\d\d-\d\d \S+ (\w+) ", ln)
        if head:
            keep = head[1] in ("WARNING", "ERROR", "CRITICAL")
        if keep:
            bad.append(ln[:300])
    return bad[-45:], [ln[:220] for ln in lines if not _NOISE.search(ln)][-45:]


# --- comprobaciones ---------------------------------------------------------------------------


def _row(id_: str, name: str, ok: bool | None, text: str, fix: str = "") -> dict:
    """ok: True bien, False mal, None = regular (se puede seguir usando)."""
    return {"id": id_, "name": name, "ok": ok, "text": text, "fix": fix}


async def _reach(client: httpx.AsyncClient, url: str, **kw) -> Exception | None:  # noqa: ANN003
    try:
        r = await client.get(url, timeout=8, **kw)
        r.raise_for_status()
    except (httpx.HTTPError, ValueError) as e:
        return e
    return None


async def _rd(client: httpx.AsyncClient) -> dict | None:
    if not config.RD_TOKEN:
        return None
    try:
        r = await client.get("https://api.real-debrid.com/rest/1.0/user", timeout=8,
                             headers={"Authorization": f"Bearer {config.RD_TOKEN}"})  # fmt: skip
        if r.status_code in (401, 403):
            return _row("rd", "Real-Debrid", False, "No acepta tu clave. Ponla otra vez.", "setup")
        r.raise_for_status()
        u = r.json()
    except (httpx.HTTPError, ValueError) as e:
        return _row("rd", "Real-Debrid", False, plain(e))
    until = str(u.get("expiration") or "")[:10]
    if u.get("type") != "premium":
        return _row("rd", "Real-Debrid", False,
                    "Tu cuenta ya no es premium: renuévala para poder ver nada.")  # fmt: skip
    day = "/".join(reversed(until.split("-")))
    return _row("rd", "Real-Debrid", True, f"Cuenta activa hasta el {day}" if day else "Activa")


async def checks(app_) -> list[dict]:  # noqa: ANN001
    client: httpx.AsyncClient = app_.state.http
    net, rd, kitsu, nyaa, anilist = await asyncio.gather(
        _reach(client, "https://www.google.com/generate_204"),
        _rd(client),
        _reach(client, f"{config.KITSU_API}/anime/1"),
        _reach(client, "https://nyaa.si/?page=rss&q=frieren&c=1_0"),
        client.post("https://graphql.anilist.co", json={"query": "{Media(id:1){id}}"}, timeout=8),
        return_exceptions=True,
    )
    if isinstance(net, Exception) and isinstance(kitsu, Exception):
        return [_row("net", "Internet", False, "No hay conexión. Comprueba el wifi o el cable.")]
    out = [_row("net", "Internet", True, "Conectado")]
    if isinstance(rd, dict):
        out.append(rd)
    if config.TORBOX_API_KEY:
        on = app_.state.tb.active
        out.append(
            _row(
                "tb",
                "TorBox",
                True if on else None if config.RD_TOKEN else False,
                "Cuenta activa" if on else "Sin plan activo: no se está usando",
            )
        )
    if not config.RD_TOKEN and not config.TORBOX_API_KEY:
        out.append(_row("rd", "Tu cuenta", False, "Falta poner Real-Debrid o TorBox.", "setup"))
    player = getattr(app_.state, "player", None)
    has_mpv = player.available if player else bool(config.MPV_PATH)
    out.append(_row("mpv", "Reproductor (MPV)", has_mpv,
                    "Listo" if has_mpv else "No lo encuentro. Vuelve a ponerlo.",
                    "" if has_mpv else "setup"))  # fmt: skip
    ai = app_.state.ai.info()
    if ai.get("available"):
        bad = ai.get("state") in ("error", "missing")
        out.append(_row("ai", "IA de traducir", None if bad else True,
                        f"{ai.get('why') or 'No ha arrancado'}" if bad else "Lista"))  # fmt: skip
    err = lambda e: isinstance(e, Exception) or getattr(e, "status_code", 200) >= 400  # noqa: E731
    out.append(_row("kitsu", "Fichas de anime", not err(kitsu),
                    "Kitsu funciona" if not err(kitsu) else
                    "Kitsu está caído. Lo que ya habías abierto sigue funcionando."))  # fmt: skip
    out.append(
        _row(
            "nyaa",
            "Buscador de episodios",
            None if err(nyaa) else True,
            "Nyaa funciona"
            if not err(nyaa)
            else "Nyaa no contesta: tiro de nekoBT y Torrentio, puede haber menos.",
        )
    )
    if err(anilist):
        out.append(
            _row(
                "anilist",
                "Portada, Para ti y retos",
                None,
                "AniList no contesta: esas partes pueden salir vacías un rato.",
            )
        )
    try:
        from app.setup import _free_gb

        if (free := _free_gb()) < 3:
            out.append(_row("disk", "Disco", False, f"Solo quedan {free} GB libres. Haz hueco."))
    except OSError:
        pass
    return out


def text_report(app_, rows: list[dict]) -> str:  # noqa: ANN001
    from app.updater import installed, is_dev
    from app.webapp import settings, state

    st = state(app_)
    v = "desarrollo" if is_dev() else (installed().get("sha") or "?")[:7]
    mark = {True: "OK", False: "MAL", None: "regular"}
    ai = app_.state.ai.info()
    bad, last = pick_lines(log_tail(config.LOG_DIR / "addon.log"))
    sup = [ln[:200] for ln in log_tail(config.LOG_DIR / "supervisor.log", 20_000)][-6:]
    info = {
        "versión": v, "fecha": time.strftime("%Y-%m-%d %H:%M"),
        "sistema": f"{platform.system()} {platform.release()} ({platform.version()})",
        "python": platform.python_version(),
        "cuentas": f"RD {'sí' if config.RD_TOKEN else 'no'}, "
                   f"TorBox {'activo' if app_.state.tb.active else 'no'}",
        "IA": f"{ai.get('model')} {ai.get('state')} gpu={ai.get('gpu_pct')} {ai.get('why') or ''}"
              if ai.get("available") else "no instalada",
        "opciones": ", ".join(f"{k}={x}" for k, x in settings(app_).data.items()),
        "lo último": f"{st.stage} · {st.title or '-'} · {st.text or '-'} · subs {st.subs or '-'}",
        "archivo": st.release or "-",
    }  # fmt: skip
    parts = [
        "INFORME DE MONFIANIME", *(f"{k}: {x}" for k, x in info.items()),
        "", "COMPROBACIONES", *(f"[{mark[r['ok']]}] {r['name']}: {r['text']}" for r in rows),
        "", "PROBLEMAS EN EL REGISTRO", *(bad or ["(ninguno)"]),
        "", "LO ÚLTIMO QUE HA PASADO", *last, "", "ARRANQUES", *sup,
    ]  # fmt: skip
    text = clean("\n".join(parts))
    if len(text) > MAX_CHARS:  # lo del principio y lo más reciente
        text = text[:7000] + "\n[…]\n" + text[-(MAX_CHARS - 7010) :]
    return text


@router.post("/api/report")
async def api_report(request: Request) -> JSONResponse:
    from app.webapp import _deny, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    try:
        rows = await checks(request.app)
    except Exception as e:  # justo esto no puede fallar: el informe sale igual
        log.exception("Comprobaciones")
        rows = [_row("app", "MonfiAnime", False, plain(e))]
    text = await asyncio.to_thread(text_report, request.app, rows)
    return JSONResponse({"checks": rows, "report": text})


@router.post("/api/report/client")
async def api_report_client(request: Request) -> JSONResponse:
    """Fallos de la propia ventana: al registro, que es donde se buscan."""
    from app.webapp import _deny, _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    now = time.time()
    if len(_client_at) == CLIENT_PER_MIN and now - _client_at[0] < 60:
        return JSONResponse({"ok": False})
    _client_at.append(now)
    body = await _json(request)
    text = " ".join(str(body.get("error", "")).split())[:400]
    log.warning("Fallo en la app (%s): %s", str(body.get("where", ""))[:80], text)
    return JSONResponse({"ok": True})
