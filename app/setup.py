"""Asistente de primera configuración (y "Ajustes de cuentas" después): comprueba los
requisitos del PC, valida las claves, guarda el .env, instala la IA local (Ollama portable +
el modelo que quepa en la gráfica) y MPV si no lo hay. Al guardar, el servidor se reinicia
solo (el supervisor lo relanza) para cargar la configuración nueva."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.errors import plain

log = logging.getLogger("monfianime.setup")
router = APIRouter()
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXIT_RESTART = 75  # el supervisor relanza el servidor
# Instalación de la IA en marcha: si el servidor se reinicia a medias (al guardar las claves, o
# si se apaga el PC), al volver sigue sola. Ollama retoma el modelo por donde iba.
AI_PENDING = config.DATA_DIR / "ai-install.json"
# Lo que falta por instalar tras el asistente ({"mpv": true, "ai": true}). Se guardan las claves,
# el servidor se reinicia UNA vez y al volver lo instala todo seguido: nada lo corta a medias.
INSTALL_PENDING = config.DATA_DIR / "setup-install.json"
LABELS = {"mpv": "Reproductor (MPV)", "ai": "Traductor con IA"}
RETRIES = 6
DISK_GB = {"gemma4:12b": 16, "gemma4:e4b": 12}
OLLAMA_ZIP = "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip"
KEYS = {
    "rd_token": "RD_TOKEN",
    "torbox_key": "TORBOX_API_KEY",
    "os_key": "OPENSUBTITLES_API_KEY",
    "os_user": "OPENSUBTITLES_USER",
    "os_pass": "OPENSUBTITLES_PASS",
    "deepl_key": "DEEPL_API_KEY",
    "mpv_path": "MPV_PATH",
    "ollama_model": "OLLAMA_MODEL",
    "update_token": "UPDATE_TOKEN",
}

SERVICE_KEYS = {"rd": "RD_TOKEN", "torbox": "TORBOX_API_KEY", "deepl": "DEEPL_API_KEY",
                "github": "UPDATE_TOKEN"}  # fmt: skip

# Tareas largas (descargas) con su progreso, para que la página las muestre.
jobs: dict[str, dict] = {}


def _guard(request: Request) -> JSONResponse | None:
    from app.webapp import _deny, check_request

    why = check_request(request, need_token=True)
    return _deny(why) if why else None


def gpu() -> dict:
    """Gráfica NVIDIA y su memoria (nvidia-smi). Sin NVIDIA: {}."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {}
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW,
        ).stdout.strip().splitlines()  # fmt: skip
        name, mem = out[0].rsplit(",", 1)
        return {"name": name.strip(), "vram_mb": int(float(mem))}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


def model_for(vram_mb: int) -> str | None:
    """Modelo de traducción que cabe en la gráfica (con margen para el contexto)."""
    if vram_mb >= 14000:
        return "gemma4:12b"  # ~8 GB, la mejor calidad
    if vram_mb >= 6000:
        return "gemma4:e4b"  # más ligero
    return None  # sin gráfica suficiente: DeepL


def update_env(path: Path, values: dict[str, str]) -> None:
    """Cambia/añade claves del .env sin tocar el resto (ni comentarios)."""
    lines = path.read_text("utf-8-sig").splitlines() if path.exists() else []
    seen = set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in values:
            lines[i] = f"{key}={values[key]}"
            seen.add(key)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\r\n".join(lines) + "\r\n", "utf-8")
    tmp.replace(path)


def _model_installed(model: str) -> bool:
    name, _, tag = model.partition(":")
    manifests = config.OLLAMA_DIR / "models" / "manifests" / "registry.ollama.ai" / "library"
    return (manifests / name / (tag or "latest")).exists()


def _free_gb() -> int:
    try:
        return int(shutil.disk_usage(config.ROOT).free / 1e9)
    except OSError:
        return 999


def friendly(e: Exception) -> str:
    """El fallo, dicho para quien está instalando."""
    if isinstance(e, httpx.TransportError):
        return "Se ha cortado internet. Comprueba la conexión y vuelve a probar"
    if isinstance(e, zipfile.BadZipFile):
        return "La descarga llegó dañada. Vuelve a probar"
    if isinstance(e, OSError) and e.errno == 28:
        return "No queda espacio en el disco"
    return str(e) or type(e).__name__


def install_state() -> dict:
    """Para la pantalla de instalación: qué se instala, por dónde va y qué ha fallado."""
    items = [{"id": k, "label": LABELS[k], **jobs[k]} for k in LABELS if k in jobs]
    return {"items": items, "active": any(x["state"] in ("queued", "running") for x in items)}


@router.get("/api/setup/status")
async def setup_status(request: Request) -> dict:
    g = await asyncio.to_thread(gpu)
    suggested = model_for(g.get("vram_mb", 0)) if g else None
    model = os.getenv("OLLAMA_MODEL") or suggested or config.OLLAMA_MODEL
    return {
        "configured": bool(config.RD_TOKEN or config.TORBOX_API_KEY),
        "gpu": g,
        "suggested_model": suggested,
        "model": model,
        "ollama": config.OLLAMA_EXE.exists(),
        "model_installed": config.OLLAMA_EXE.exists() and _model_installed(model),
        "ffmpeg": bool(shutil.which(config.FFMPEG_PATH) or Path(config.FFMPEG_PATH).exists()),
        "alass": Path(config.ALASS_PATH).exists() or bool(shutil.which(config.ALASS_PATH)),
        "mpv": config.MPV_PATH if config.MPV_PATH and Path(config.MPV_PATH).exists() else "",
        "mpv_profile": _has_profile(),
        "mpv_own": (config.MPV_CONFIG_DIR / "mpv.conf").exists(),
        "mpv_portable": bool(config.MPV_PATH)
        and (Path(config.MPV_PATH).parent / "portable_config").is_dir(),
        "keys": {k: bool(os.getenv(v, "").strip()) for k, v in KEYS.items() if k != "mpv_path"},
        "jobs": jobs,
        "install": install_state(),
        "free_gb": _free_gb(),
    }


@router.post("/api/setup/test")
async def setup_test(request: Request) -> JSONResponse:
    """Prueba una clave sin guardarla: {"service": "rd"|"torbox"|"deepl", "key": "..."}."""
    if (deny := _guard(request)) is not None:
        return deny
    body = await request.json()
    service, key = body.get("service"), str(body.get("key", "")).strip()
    if not key and body.get("saved"):  # comprobar la que ya está guardada (sin enseñarla)
        key = os.getenv(SERVICE_KEYS.get(service, ""), "").strip()
        if not key:
            return JSONResponse({"ok": False, "error": "No hay ninguna guardada"})
    client: httpx.AsyncClient = request.app.state.http
    try:
        if service == "rd":
            r = await client.get(
                "https://api.real-debrid.com/rest/1.0/user",
                headers={"Authorization": f"Bearer {key}"}, timeout=10,
            )  # fmt: skip
            if r.status_code != 200:
                return JSONResponse({"ok": False, "error": "Token de Real-Debrid no válido"})
            u = r.json()
            premium = u.get("type") == "premium"
            err = "" if premium else "La cuenta no es premium"
            until = (u.get("expiration") or "")[:10]
            return JSONResponse(
                {"ok": premium, "user": u.get("username"), "until": until, "error": err}
            )
        if service == "torbox":
            r = await client.get(
                "https://api.torbox.app/v1/api/user/me",
                headers={"Authorization": f"Bearer {key}"}, timeout=10,
            )  # fmt: skip
            data = (r.json() or {}).get("data") or {}
            ok = r.status_code == 200 and bool(data.get("plan"))
            err = "" if ok else "Clave no válida o cuenta sin plan"
            return JSONResponse({"ok": ok, "user": data.get("email", ""), "error": err})
        if service == "github":
            from app.updater import API, _repo

            r = await client.get(
                f"{API}/repos/{_repo()}",
                headers={"Authorization": f"Bearer {key}", "User-Agent": config.USER_AGENT},
                timeout=10,
            )  # fmt: skip
            if r.status_code != 200:
                return JSONResponse({"ok": False, "error": "Sin acceso al repo con ese código"})
            return JSONResponse({"ok": True, "user": f"acceso a {r.json().get('full_name')}"})
        if service == "deepl":
            host = "api-free.deepl.com" if key.endswith(":fx") else "api.deepl.com"
            r = await client.get(
                f"https://{host}/v2/usage",
                headers={"Authorization": f"DeepL-Auth-Key {key}"}, timeout=10,
            )  # fmt: skip
            if r.status_code != 200:
                return JSONResponse({"ok": False, "error": "Clave de DeepL no válida"})
            u = r.json()
            left = int(u["character_limit"]) - int(u["character_count"])
            return JSONResponse({"ok": True, "user": f"{left:,} caracteres disponibles"})
    except (httpx.HTTPError, ValueError, KeyError) as e:
        return JSONResponse({"ok": False, "error": f"No se pudo comprobar. {plain(e)}"})
    return JSONResponse({"ok": False, "error": "Servicio desconocido"}, status_code=400)


def _values(body: dict) -> dict[str, str]:
    values = {}
    for field, env in KEYS.items():
        if field in body and body[field] is not None:
            v = str(body[field]).strip().replace("\n", "").replace("\r", "")
            if v or field == "mpv_path":
                values[env] = v
    return values


@router.post("/api/setup/finish")
async def setup_finish(request: Request) -> JSONResponse:
    """Último paso del asistente: guarda las claves e instala lo elegido ({mpv, ai})."""
    if (deny := _guard(request)) is not None:
        return deny
    body = await request.json()
    if install_state()["active"]:
        return JSONResponse({"ok": True})
    values = _values(body)
    todo = {k: True for k in LABELS if body.get(k)}
    jobs.clear()
    if todo:
        INSTALL_PENDING.parent.mkdir(parents=True, exist_ok=True)
        INSTALL_PENDING.write_text(json.dumps(todo), "utf-8")
    if values:
        update_env(config.ROOT / ".env", values)
        log.info("Asistente: guardado (%s); reinicio", ", ".join(sorted(values)))
        asyncio.get_running_loop().call_later(1.0, os._exit, EXIT_RESTART)
    elif todo:
        from app.main import _spawn

        for k in todo:
            jobs[k] = {"state": "queued", "step": "En espera", "pct": 0}
        _spawn(resume(request.app))
    return JSONResponse({"ok": True, "restarting": bool(values)})


async def resume(app_) -> None:  # noqa: ANN001
    """Instala lo que dejó pedido el asistente (al arrancar y al pulsar "Reintentar")."""
    try:
        todo = json.loads(INSTALL_PENDING.read_text("utf-8"))
        todo = [k for k in LABELS if todo.get(k)]
    except (OSError, ValueError, AttributeError):
        return await resume_ai(app_)
    for k in todo:
        jobs[k] = {"state": "queued", "step": "En espera", "pct": 0}
    if "mpv" in todo:
        await _install_mpv()
        # Si falla no se repite solo en cada arranque (pide permiso a Windows): con el botón.
        INSTALL_PENDING.write_text(json.dumps({"ai": "ai" in todo}), "utf-8")
    if "ai" in todo:
        await _setup_ai(app_)
    INSTALL_PENDING.unlink(missing_ok=True)


async def _setup_ai(app_) -> None:  # noqa: ANN001
    g = await asyncio.to_thread(gpu)
    if model := model_for(g.get("vram_mb", 0)):
        await _install_ai(app_, model)
    else:
        jobs["ai"] = {"state": "error", "step": "Tu gráfica no da para la IA local", "pct": 0}


@router.post("/api/setup/save")
async def setup_save(request: Request) -> JSONResponse:
    """Guarda las claves en el .env y reinicia el servidor para cargarlas."""
    if (deny := _guard(request)) is not None:
        return deny
    values = _values(await request.json())
    if not values:
        return JSONResponse({"ok": False, "error": "Nada que guardar"})
    update_env(config.ROOT / ".env", values)
    log.info("Configuración guardada (%s); reinicio para cargarla", ", ".join(sorted(values)))
    asyncio.get_running_loop().call_later(1.0, os._exit, EXIT_RESTART)
    return JSONResponse({"ok": True, "restarting": True})


# --- instalaciones en segundo plano -----------------------------------------------


async def _retry(job: dict, step: str, fn) -> None:  # noqa: ANN001
    """Un corte de internet no tira la instalación: se reintenta y sigue por donde iba."""
    for n in range(1, RETRIES + 1):
        job["step"] = step
        try:
            return await fn()
        except httpx.TransportError as e:
            if n == RETRIES:
                raise
            log.info("Instalación: se cortó (%s); intento %d", type(e).__name__, n + 1)
            job["step"] = "Se ha cortado internet. Lo intento otra vez…"
            await asyncio.sleep(5 * n)


async def _download(client: httpx.AsyncClient, url: str, dest: Path, job: dict) -> None:
    done = dest.stat().st_size if dest.exists() else 0
    headers = {"Range": f"bytes={done}-"} if done else {}
    slow = httpx.Timeout(30, read=60)
    async with client.stream("GET", url, headers=headers, follow_redirects=True, timeout=slow) as r:
        if r.status_code == 416:  # ya estaba entero
            return
        r.raise_for_status()
        if r.status_code != 206:
            done = 0
        total = done + int(r.headers.get("content-length") or 0)
        with dest.open("ab" if done else "wb") as f:
            async for chunk in r.aiter_bytes(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total:
                    job["pct"] = round(100 * done / total)


async def _install_ai(app_, model: str) -> None:  # noqa: ANN001
    job = jobs["ai"] = {"state": "running", "step": "Preparando…", "pct": 0}
    client: httpx.AsyncClient = app_.state.http
    try:
        AI_PENDING.parent.mkdir(parents=True, exist_ok=True)
        AI_PENDING.write_text(json.dumps({"model": model}), "utf-8")
        if not config.OLLAMA_EXE.exists():
            need, free = DISK_GB.get(model, 12), _free_gb()
            if free < need:
                raise RuntimeError(f"Hacen falta {need} GB libres en el disco y quedan {free}")
            config.OLLAMA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = config.OLLAMA_DIR / "ollama.zip.part"
            await _retry(job, "Descargando el motor (1 de 2)",
                         lambda: _download(client, OLLAMA_ZIP, tmp, job))  # fmt: skip
            job["step"], job["pct"] = "Descomprimiendo…", 100

            def unzip() -> None:
                try:
                    with zipfile.ZipFile(tmp) as z:
                        z.extractall(config.OLLAMA_DIR)
                finally:
                    tmp.unlink(missing_ok=True)  # si estaba dañado, la próxima vez desde cero

            await asyncio.to_thread(unzip)
        ai = app_.state.ai
        await ai.ensure(client)
        job["pct"] = 0

        async def pull() -> None:
            async with client.stream(
                "POST", f"{ai.url}/api/pull", json={"model": model}, timeout=None
            ) as r:
                async for line in r.aiter_lines():
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if msg.get("error"):
                        if re.search("space|memory|version|not found|exist", msg["error"], re.I):
                            raise RuntimeError(msg["error"])
                        raise httpx.ReadError(msg["error"])  # la red: se reintenta
                    if msg.get("total"):
                        job["pct"] = round(100 * msg.get("completed", 0) / msg["total"])

        await _retry(job, "Descargando el traductor (2 de 2)", pull)
        update_env(config.ROOT / ".env", {"OLLAMA_MODEL": model})
        config.OLLAMA_MODEL = ai.model = model  # sin esperar a reiniciar
        AI_PENDING.unlink(missing_ok=True)
        from app.main import _spawn

        _spawn(ai.warm(client))
        job.update(state="done", step="Listo", pct=100)
    except Exception as e:  # noqa: BLE001
        log.exception("Instalar la IA falló")
        job.update(state="error", step=friendly(e))


async def resume_ai(app_) -> None:  # noqa: ANN001
    """Al arrancar: termina la instalación de la IA que se quedó a medias."""
    try:
        model = json.loads(AI_PENDING.read_text("utf-8"))["model"]
    except (OSError, ValueError, KeyError, TypeError):
        return
    log.info("IA: sigo con la instalación que quedó a medias (%s)", model)
    await _install_ai(app_, str(model))


def ai_info(app_) -> dict:  # noqa: ANN001
    """Estado de la IA para la app, contando la instalación en marcha."""
    out, job = app_.state.ai.info(), jobs.get("ai") or {}
    if job.get("state") == "running":
        out |= {"available": True, "state": "installing", "why": job["step"], "pct": job["pct"]}
    return out


@router.post("/api/setup/install_ai")
async def setup_install_ai(request: Request) -> JSONResponse:
    if (deny := _guard(request)) is not None:
        return deny
    if jobs.get("ai", {}).get("state") == "running":
        return JSONResponse({"ok": True})
    body = await request.json()
    g = await asyncio.to_thread(gpu)
    model = body.get("model") or model_for(g.get("vram_mb", 0))
    if not model:
        return JSONResponse({"ok": False, "error": "Tu gráfica no da para la IA local"})
    from app.main import _spawn

    _spawn(_install_ai(request.app, model))
    return JSONResponse({"ok": True, "model": model})


PROFILE_SRC = config.ROOT / "mpv" / "profile"
_SKIP = ("screenshots/", "docs/", ".github/", "index.html", "sitemap.xml", "favicon.svg")


def _has_profile() -> bool:
    """¿MPV verá lo mismo que en MonfiAnime? (un MPV portable con su config cuenta como sí)."""
    from app.player import own_config_dir

    if config.MPV_PATH and (Path(config.MPV_PATH).parent / "portable_config").is_dir():
        return True
    return own_config_dir(Path(config.MPV_PATH or "mpv.exe")) is not None


def install_profile(zip_bytes: bytes, dest: Path = config.MPV_CONFIG_DIR) -> int:
    """MPV Anime Build (zip de GitHub) en `dest` + los ajustes de MonfiAnime (mpv/profile):
    atajos de subtítulos, modo anime activado, tamaño de subs recordado... Devuelve nº ficheros."""
    import io

    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for info in z.infolist():
            rel = info.filename.split("/", 1)[1] if "/" in info.filename else ""
            if not rel or info.is_dir() or rel.startswith(_SKIP):
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(info))
            n += 1
    for f in PROFILE_SRC.rglob("*"):
        if f.is_file():
            target = dest / f.relative_to(PROFILE_SRC)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, target)
            n += 1
    return n


async def _install_mpv() -> None:
    job = jobs["mpv"] = {"state": "running", "step": "Buscando MPV…", "pct": 0}
    try:
        if not (config.MPV_PATH and Path(config.MPV_PATH).exists()):
            # El paquete de winget (instalador Inno) va a "Program Files\\MPV Player" y pide
            # permiso de administrador: Windows enseña el aviso y hay que aceptarlo.
            path = config._find_mpv()
            if not path:
                job.update(step="Windows te va a pedir permiso: pulsa «Sí»", pct=20)
                path = await _winget_mpv()
            update_env(config.ROOT / ".env", {"MPV_PATH": path})
            config.MPV_PATH = path
        if not (config.MPV_CONFIG_DIR / "mpv.conf").exists():
            job.update(step="Descargando la configuración de anime", pct=60)
            async with httpx.AsyncClient(follow_redirects=True, timeout=120) as c:
                r = await c.get(config.ANIME_BUILD_ZIP)
                r.raise_for_status()
            await asyncio.to_thread(install_profile, r.content)
        job.update(state="done", step="Listo", pct=100, path=config.MPV_PATH)
    except Exception as e:  # noqa: BLE001
        log.exception("Instalar MPV falló")
        job.update(state="error", step=friendly(e))


APP_INSTALLER = "https://apps.microsoft.com/detail/9NBLGGH4NNS1"


async def _winget() -> str | None:
    """Ruta de winget. Si "App Installer" está pero sin registrar (pasa en algunos Windows 10),
    se registra; si no existe, None."""
    if found := shutil.which("winget"):
        return found
    p = await asyncio.create_subprocess_exec(
        "powershell", "-NoProfile", "-Command",
        "Add-AppxPackage -RegisterByFamilyName -MainPackage "
        "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    )  # fmt: skip
    await p.wait()
    exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "winget.exe"
    return str(exe) if exe.exists() else shutil.which("winget")


async def _winget_mpv() -> str:
    winget = await _winget()
    if not winget:
        raise RuntimeError(
            "Este PC no tiene winget. Instala «App Installer» desde la Microsoft Store "
            f"({APP_INSTALLER}) y vuelve a probar, o instala MPV tú y elige «Ya tengo MPV»."
        )
    p = await asyncio.create_subprocess_exec(
        winget, "install", "-e", "--id", "shinchiro.mpv", "--silent",
        "--accept-package-agreements", "--accept-source-agreements",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        creationflags=_NO_WINDOW,
    )  # fmt: skip
    out, _ = await p.communicate()
    path = config._find_mpv()
    if not path:
        lines = [x.strip() for x in out.decode("utf-8", "replace").splitlines() if x.strip()]
        log.warning("winget mpv (código %s): %s", p.returncode, " | ".join(lines[-5:]))
        raise RuntimeError(
            f"MPV no se instaló (winget: {lines[-1] if lines else p.returncode}). "
            "Instálalo desde mpv.io y elige «Ya tengo MPV» en el primer paso."
        )
    return path


@router.post("/api/setup/install_mpv")
async def setup_install_mpv(request: Request) -> JSONResponse:
    if (deny := _guard(request)) is not None:
        return deny
    from app.main import _spawn

    _spawn(_install_mpv())
    return JSONResponse({"ok": True})


@router.post("/api/restart")
async def restart(request: Request) -> JSONResponse:
    """Reinicia el servidor (el supervisor lo relanza al momento)."""
    if (deny := _guard(request)) is not None:
        return deny
    asyncio.get_running_loop().call_later(0.5, os._exit, EXIT_RESTART)
    return JSONResponse({"ok": True})
