"""MonfiAnime en el iPad (o cualquier dispositivo de casa): la misma app en Safari, añadida a
la pantalla de inicio, y el vídeo en VLC. El PC hace todo el trabajo (búsqueda, debrid,
subtítulos, IA); el iPad solo muestra la app y reproduce.

Con REMOTE=1 se abre un segundo puerto (REMOTE_PORT, 7001) en la red de casa. Seguridad:
- Solo IPs privadas y Host con IP literal (contra DNS rebinding).
- Hay que emparejar el dispositivo con el código de 6 cifras que enseña el PC (10 min,
  10 intentos); después va una cookie HttpOnly. Los POST llevan además una cabecera propia.
- Por ese puerto solo va la app y su API: nada de Stremio, asistente, actualizaciones,
  reinicio, IA ni MPV del PC.
- VLC no lleva la cookie: el vídeo y los subtítulos van por enlaces con un token aleatorio
  de un solo vídeo (12 h). El enlace del vídeo redirige al del debrid, que no sale en VLC.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import secrets
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

from app import config
from app.errors import plain

log = logging.getLogger("monfianime.remote")
router = APIRouter()

COOKIE = "monfi_dev"
CODE_TTL = 600
CODE_TRIES = 10
CAP_TTL = 12 * 3600
VLC_STORE = "https://apps.apple.com/app/vlc-media-player/id650377962"

# Lo que el iPad no puede pedir (aunque esté emparejado).
BLOCKED = ("/api/sync", "/api/setup", "/api/update", "/api/restart", "/api/ai/", "/api/remote/info",
           "/api/remote/enable", "/api/remote/forget", "/api/remote/firewall")  # fmt: skip
BLOCKED_EXACT = {"/api/play", "/api/status", "/api/report"}  # MPV del PC


def is_remote(request: Request) -> bool:
    server = request.scope.get("server") or (None, None)
    return config.REMOTE and server[1] == config.REMOTE_PORT


def _ip_literal_host(host: str) -> bool:
    name = host.rsplit(":", 1)[0].strip("[]")
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def client_ok(request: Request) -> bool:
    try:
        ip = ipaddress.ip_address((request.client.host if request.client else "") or "")
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


# --- dispositivos emparejados -----------------------------------------------------------


class Devices:
    def __init__(self, path: Path = config.DATA_DIR / "devices.json") -> None:
        self.path = Path(path)

    def load(self) -> dict:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), "utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _h(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def add(self, name: str) -> str:
        token = secrets.token_urlsafe(32)
        data = self.load()
        data[self._h(token)] = {"name": name[:80], "created": time.time()}
        self._write(data)
        return token

    def ok(self, token: str | None) -> bool:
        return bool(token) and self._h(token) in self.load()

    def clear(self) -> None:
        self._write({})


devices = Devices()
_pair: dict = {"code": "", "until": 0.0, "tries": 0}


def pair_code() -> dict:
    """Código vigente (se renueva al caducar o al agotar los intentos)."""
    if time.time() > _pair["until"] or _pair["tries"] >= CODE_TRIES:
        _pair.update(code=f"{secrets.randbelow(10**6):06d}", until=time.time() + CODE_TTL, tries=0)
    return {"code": _pair["code"], "until": _pair["until"]}


def check_code(code: str) -> bool:
    if not _pair["code"] or time.time() > _pair["until"] or _pair["tries"] >= CODE_TRIES:
        return False
    _pair["tries"] += 1
    return secrets.compare_digest(code.strip(), _pair["code"])


def paired(request: Request) -> bool:
    return devices.ok(request.cookies.get(COOKIE))


def guard(request: Request) -> JSONResponse | HTMLResponse | None:
    """Respuesta de rechazo para una petición por el puerto de casa, o None si pasa."""
    path = request.url.path
    if not client_ok(request) or not _ip_literal_host(request.headers.get("host", "")):
        return JSONResponse({"error": "no permitido"}, status_code=403)
    request.state.remote = True
    if path.startswith(("/app/", "/rv/", "/rs/")) or path in ("/", "/manifest.webmanifest"):
        return None  # estáticos, enlaces de VLC (con su token) y la página (o el emparejamiento)
    if not path.startswith("/api/"):
        return JSONResponse({"error": "no encontrado"}, status_code=404)
    if path.startswith(BLOCKED) or path in BLOCKED_EXACT:
        return JSONResponse({"error": "no disponible desde otros dispositivos"}, status_code=403)
    if request.method != "GET" and request.headers.get("x-monfi-remote") != "1":
        return JSONResponse({"error": "no permitido"}, status_code=403)
    if path == "/api/remote/pair" or paired(request):
        return None
    return JSONResponse({"error": "dispositivo sin emparejar", "pair": True}, status_code=401)


# --- enlaces para VLC ----------------------------------------------------------------------

_caps: dict[str, tuple[float, str, object]] = {}


def cap(kind: str, target: object) -> str:
    now = time.time()
    for k in [k for k, v in _caps.items() if v[0] < now]:
        del _caps[k]
    token = secrets.token_urlsafe(18)
    _caps[token] = (now + CAP_TTL, kind, target)
    return token


def _cap_get(token: str, kind: str) -> object | None:
    hit = _caps.get(token)
    if not hit or hit[0] < time.time() or hit[1] != kind:
        return None
    return hit[2]


@router.get("/rv/{token}", response_model=None)
async def video_link(token: str) -> RedirectResponse | JSONResponse:
    url = _cap_get(token, "video")
    if url is None:
        return JSONResponse({"error": "enlace caducado"}, status_code=404)
    return RedirectResponse(str(url), status_code=302)


@router.get("/rs/{token}.srt", response_model=None)
async def sub_link(token: str) -> FileResponse | JSONResponse:
    path = _cap_get(token, "sub")
    if path is None or not Path(path).exists():
        return JSONResponse({"error": "enlace caducado"}, status_code=404)
    return FileResponse(path, media_type="application/x-subrip; charset=utf-8")


def vlc_url(host: str, video: str, sub: str | None) -> str:
    base = f"http://{host}"
    url = f"vlc-x-callback://x-callback-url/stream?url={quote(base + '/rv/' + video, safe='')}"
    if sub:
        url += f"&sub={quote(base + '/rs/' + sub + '.srt', safe='')}"
    return url


# --- ver en el iPad ---------------------------------------------------------------------------


@dataclass
class RemotePlay:
    id: int = 0
    stage: str = "idle"  # idle | searching | resolving | subs | ready | error
    text: str = ""
    title: str = ""
    release: str = ""
    kitsu_id: str = ""
    ep: int | None = None
    subs: str = ""  # embedded | sync | translating | translated | none
    progress: int | None = None
    no_subs_why: str = ""  # signs_only | no_english | "" (por qué no hay subs ES)
    open: str = ""
    resume: float | None = None
    audio_es: bool = False
    skip: asyncio.Event = field(default_factory=asyncio.Event)


def _rstate(app_) -> RemotePlay:  # noqa: ANN001
    if not hasattr(app_.state, "rplay"):
        app_.state.rplay = RemotePlay()
    return app_.state.rplay


async def _wait(ev: asyncio.Event, skip: asyncio.Event, timeout: float) -> None:
    tasks = {asyncio.ensure_future(ev.wait()), asyncio.ensure_future(skip.wait())}
    try:
        await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()


async def _subs_for_vlc(app_, rs: RemotePlay, job) -> Path | None:  # noqa: ANN001
    """El subtítulo español para VLC. VLC no admite añadirlo después, así que se espera
    (la app enseña el progreso y deja "Ver ya")."""
    subs = app_.state.subs
    rs.stage, rs.text = "subs", "Buscando subtítulos en español…"
    await _wait(job.searched, rs.skip, 30)
    if subs.offers_embedded(job):
        rs.subs, rs.text = "embedded", "Sacando los subtítulos en español del vídeo…"
        await _wait(job.embedded_done, rs.skip, 600)
        return job.embedded if job.embedded and Path(job.embedded).exists() else None
    if job.candidates:
        rs.subs, rs.text = "sync", "Sincronizando los subtítulos en español…"
        await _wait(job.done, rs.skip, 180)
        best = job.best or job.candidates[0]
        path = job.sync_path(best) if job.sync_path(best).exists() else job.orig_path(best)
        if path.exists():
            return path
    if subs.offers_translation(job):
        rs.subs, rs.text = "translating", "La IA de tu PC está traduciendo los subtítulos…"
        prog = subs.translation.progress
        while not job.translate_done.is_set() and not rs.skip.is_set():
            done, total = prog.get(job.key, (0, 0))
            rs.progress = round(100 * done / total) if total else None
            await _wait(job.translate_done, rs.skip, 1.5)
        if job.translated:
            rs.subs = "translated"
            return job.translated
    rs.subs = "none"
    return None


async def _run(app_, rs: RemotePlay, host: str, chosen, from_start: bool) -> None:  # noqa: ANN001
    from app import webapp
    from app.watch import resume_at

    try:
        p = await webapp.pick_and_resolve(
            app_, rs, rs.kitsu_id, rs.ep, chosen, lambda: _rstate(app_).id == rs.id
        )
    except webapp.PlayError as e:
        rs.stage, rs.text = "error", str(e)
        return
    except Exception as e:
        log.exception("iPad: no se pudo preparar")
        rs.stage, rs.text = "error", plain(e)
        return
    if app_.state.rplay is not rs:
        return
    rs.ep, rs.audio_es = p.ep, bool(p.it.audio_es)
    if not from_start:
        rs.resume = resume_at(app_.state.history.entry(rs.kitsu_id), p.ep)
    sub = None
    if p.job is not None and not rs.audio_es:
        sub = await _subs_for_vlc(app_, rs, p.job)
        if sub is None and not rs.skip.is_set():
            rs.no_subs_why = (
                "signs_only" if p.it.infohash in app_.state.subs.signs_only else "no_english"
            )
    if app_.state.rplay is not rs:
        return
    rs.open = vlc_url(host, cap("video", p.url), cap("sub", str(sub)) if sub else None)
    rs.stage, rs.text = "ready", "Listo"
    log.info("iPad: %s listo (%s)", rs.title, "con subs" if sub else "sin subs")


@router.post("/api/rplay")
async def rplay(request: Request) -> JSONResponse:
    from app import main as core
    from app.webapp import _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return JSONResponse({"error": f"no permitido ({why})"}, status_code=403)
    body = await _json(request)
    kitsu_id = str(body.get("kitsu_id") or "")
    ep = body.get("ep")
    if not kitsu_id.isdigit():
        return JSONResponse({"error": "falta kitsu_id"}, status_code=400)
    old = _rstate(request.app)
    old.skip.set()
    rs = RemotePlay(id=old.id + 1, stage="searching", text="Buscando el episodio…",
                    kitsu_id=kitsu_id, ep=int(ep) if ep not in (None, "") else None)  # fmt: skip
    request.app.state.rplay = rs
    host = request.headers.get("host", f"127.0.0.1:{config.REMOTE_PORT}")
    core._spawn(_run(request.app, rs, host, body.get("infohash"), bool(body.get("from_start"))))
    return JSONResponse({"ok": True, "id": rs.id})


@router.get("/api/rstatus")
async def rstatus(request: Request) -> dict:
    rs = _rstate(request.app)
    return {"id": rs.id, "stage": rs.stage, "text": rs.text, "title": rs.title,
            "release": rs.release, "kitsu_id": rs.kitsu_id, "ep": rs.ep, "subs": rs.subs,
            "progress": rs.progress, "open": rs.open, "resume": rs.resume,
            "audio_es": rs.audio_es, "no_subs_why": rs.no_subs_why,
            "vlc_store": VLC_STORE}  # fmt: skip


@router.post("/api/rplay/skip")
async def rplay_skip(request: Request) -> dict:
    _rstate(request.app).skip.set()
    return {"ok": True}


# --- emparejar y configurar (desde el PC) -----------------------------------------------------


@router.post("/api/remote/pair")
async def pair(request: Request) -> JSONResponse:
    from app.webapp import _json

    if not is_remote(request):
        return JSONResponse({"error": "solo desde otro dispositivo"}, status_code=400)
    body = await _json(request)
    if not check_code(str(body.get("code", ""))):
        return JSONResponse({"error": "Código incorrecto o caducado. Mira el que sale en el PC."})
    name = request.headers.get("user-agent", "dispositivo")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(COOKIE, devices.add(name), max_age=400 * 86400, httponly=True,
                    samesite="strict", path="/")  # fmt: skip
    log.info("Dispositivo emparejado: %s", name[:60])
    return resp


def lan_ip() -> str | None:
    """IP del PC en la red de casa (no envía nada: solo elige la interfaz de salida)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        return None
    return ip if ipaddress.ip_address(ip).is_private else None


HOTSPOT_IP = "192.168.137.1"  # la "zona con cobertura" de Windows usa siempre esta


def other_ips(main: str | None) -> list[str]:
    """Las demás IPs del PC por las que puede entrar un dispositivo (sin las de máquinas
    virtuales). La de la zona con cobertura de Windows, primero."""
    try:
        found = {x[4][0] for x in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    ok = [
        ip
        for ip in found - {main}
        if ipaddress.ip_address(ip).is_private
        and not ip.startswith(("127.", "169.254.", "192.168.56."))
        and (not ip.startswith("172.") or ip.startswith("172.20.10."))  # 172.20.10 = iPhone/iPad
    ]
    return sorted(ok, key=lambda ip: (ip != HOTSPOT_IP, ip))


RULE = "MonfiAnime (iPad)"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def firewall_open() -> bool | None:
    """¿Está la regla del firewall? None si no es Windows."""
    if os.name != "nt":
        return None
    p = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={RULE}"],
                       capture_output=True, creationflags=_NO_WINDOW, check=False)  # fmt: skip
    return p.returncode == 0


def firewall_args() -> list[str]:
    """Solo este puerto y solo desde la misma red; en cualquier tipo de red, porque fuera de
    casa Windows las marca como públicas."""
    return ["advfirewall", "firewall", "add", "rule", f'name="{RULE}"', "dir=in", "action=allow",
            "protocol=TCP", f"localport={config.REMOTE_PORT}", "remoteip=localsubnet",
            "profile=any"]  # fmt: skip


@router.post("/api/remote/firewall")
async def firewall(request: Request) -> JSONResponse:
    """Añade la regla; Windows pide confirmación de administrador al usuario."""
    from app.webapp import check_request

    if (why := check_request(request, need_token=True)) is not None:
        return JSONResponse({"error": f"no permitido ({why})"}, status_code=403)
    if os.name != "nt":
        return JSONResponse({"error": "solo en Windows"}, status_code=400)
    if not await asyncio.to_thread(firewall_open):
        cmd = "Start-Process netsh -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList '{}'"
        await asyncio.to_thread(
            subprocess.run,
            ["powershell", "-NoProfile", "-Command", cmd.format(" ".join(firewall_args()))],
            capture_output=True, creationflags=_NO_WINDOW, check=False, timeout=120,
        )  # fmt: skip
    ok = await asyncio.to_thread(firewall_open)
    log.info("Regla del firewall: %s", "puesta" if ok else "no se ha puesto")
    return JSONResponse({"ok": bool(ok)})


def qr_svg(text: str) -> str | None:
    try:
        import segno
    except ImportError:
        return None
    return segno.make(text, error="m").svg_inline(scale=5, dark="#08060d", light="#ffffff")


@router.get("/api/remote/info")
async def info(request: Request) -> JSONResponse:
    from app.webapp import check_request

    if (why := check_request(request, need_token=False)) is not None:
        return JSONResponse({"error": f"no permitido ({why})"}, status_code=403)
    ip = lan_ip()
    others = other_ips(ip)
    if ip is None and others:
        ip = others.pop(0)
    out: dict = {"enabled": config.REMOTE, "port": config.REMOTE_PORT, "ip": ip,
                 "devices": len(devices.load())}  # fmt: skip
    if config.REMOTE:
        out["firewall"] = await asyncio.to_thread(firewall_open)
        out["others"] = [
            {"url": f"http://{x}:{config.REMOTE_PORT}/", "hotspot": x == HOTSPOT_IP} for x in others
        ]
    if config.REMOTE and ip:
        c = pair_code()
        url = f"http://{ip}:{config.REMOTE_PORT}/"
        out.update(url=url, code=c["code"], until=c["until"], qr=qr_svg(f"{url}?code={c['code']}"))
    return JSONResponse(out)


@router.post("/api/remote/enable")
async def enable(request: Request) -> JSONResponse:
    from app.setup import EXIT_RESTART, update_env
    from app.webapp import _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return JSONResponse({"error": f"no permitido ({why})"}, status_code=403)
    on = bool((await _json(request)).get("on"))
    update_env(config.ROOT / ".env", {"REMOTE": "1" if on else "0"})
    log.info("Acceso desde otros dispositivos: %s; reinicio", "sí" if on else "no")
    asyncio.get_running_loop().call_later(0.8, os._exit, EXIT_RESTART)
    return JSONResponse({"ok": True})


@router.post("/api/remote/forget")
async def forget(request: Request) -> JSONResponse:
    from app.webapp import check_request

    if (why := check_request(request, need_token=True)) is not None:
        return JSONResponse({"error": f"no permitido ({why})"}, status_code=403)
    devices.clear()
    return JSONResponse({"ok": True})
