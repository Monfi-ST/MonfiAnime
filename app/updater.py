"""Actualizador: compara la versión instalada con la última de GitHub y, si se pide, baja el
código nuevo y reemplaza solo el programa (nunca .env, data/, logs/, tools/, .venv/).

- Versión instalada: `data/version.json` (sha del commit). Sin él = desconocida → se ofrece
  actualizar a la última. Una copia con `.git` es de desarrollo: no se actualiza sola.
- Repo público por defecto; para uno privado: `UPDATE_REPO` + `UPDATE_TOKEN` en el .env.
- Si algo falla a medias se restauran los ficheros de antes (copia en data/update/backup).
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import tomllib
import zipfile
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config

log = logging.getLogger("monfianime.updater")
router = APIRouter()
API = "https://api.github.com"
# Lo que es de cada usuario (o se descarga aparte) nunca lo toca el actualizador.
KEEP = {".env", ".git", ".venv", "data", "logs", "tools", "portable"}
CHECK_TTL = 6 * 3600
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

job: dict = {}
_checked: dict = {}


def _repo() -> str:
    return os.getenv("UPDATE_REPO", "Monfi-ST/MonfiAnime").strip()


def _headers() -> dict:
    h = {"Accept": "application/vnd.github+json", "User-Agent": config.USER_AGENT}
    if tok := os.getenv("UPDATE_TOKEN", "").strip():
        h["Authorization"] = f"Bearer {tok}"
    return h


def is_dev(root: Path = config.ROOT) -> bool:
    return (root / ".git").exists()


def installed(root: Path = config.ROOT) -> dict:
    try:
        return json.loads((root / "data" / "version.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _managed(rel: str) -> bool:
    top = rel.split("/", 1)[0]
    return bool(rel) and top not in KEEP and "__pycache__" not in rel


async def check(client: httpx.AsyncClient, force: bool = False) -> dict:
    """{available, current, latest, commits: [{sha, msg, date}], error?}"""
    if is_dev():
        return {"dev": True, "available": False}
    if not force and _checked.get("at", 0) > time.time() - CHECK_TTL:
        return _checked["result"]
    cur = installed().get("sha")
    try:
        r = await client.get(f"{API}/repos/{_repo()}/commits/main", headers=_headers(), timeout=15)
        if r.status_code in (401, 403, 404):
            return {"available": False, "error": "token", "current": cur}
        r.raise_for_status()
        latest = r.json()["sha"]
        commits: list[dict] = []
        if latest != cur:
            url = (
                f"{API}/repos/{_repo()}/compare/{cur}...{latest}"
                if cur
                else f"{API}/repos/{_repo()}/commits?per_page=8"
            )
            c = await client.get(url, headers=_headers(), timeout=15)
            data = c.json() if c.status_code == 200 else []
            items = data.get("commits", []) if isinstance(data, dict) else data
            commits = [
                {"sha": it["sha"][:7], "msg": msg, "date": it["commit"]["author"]["date"][:10]}
                for it in items
                for msg in _entries(it["commit"]["message"])
            ]
            if isinstance(data, dict):
                commits.reverse()  # compare va del más antiguo al más nuevo
        res = {"available": latest != cur, "current": cur, "latest": latest, "commits": commits}
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.warning("No se pudo comprobar si hay actualizaciones: %s", e)
        return {"available": False, "error": "red", "current": cur}
    _checked.update(at=time.time(), result=res)
    return res


def _entries(message: str) -> list[str]:
    """Novedades de un commit: las líneas "- …" del cuerpo (commits del repo público,
    que agrupan varios cambios) o, si no hay, el título."""
    lines = message.splitlines()
    items = [ln[2:].strip() for ln in lines[1:] if ln.startswith("- ")]
    return items or lines[:1]


def _digest(p: Path) -> str:
    return hashlib.sha1(p.read_bytes()).hexdigest() if p.exists() else ""


def apply_zip(data: bytes, sha: str, root: Path = config.ROOT) -> dict:
    """Instala el zip de GitHub en `root`. Devuelve {"files": n, "deps_changed": bool}.
    Ante cualquier error restaura lo anterior y relanza la excepción."""
    work = root / "data" / "update"
    backup = work / "backup"
    shutil.rmtree(backup, ignore_errors=True)
    backup.mkdir(parents=True)
    manifest_path = work / "manifest.json"
    try:
        old_manifest = set(json.loads(manifest_path.read_text("utf-8")))
    except (OSError, ValueError):
        old_manifest = set()
    pyproject_before = _digest(root / "pyproject.toml")

    new_files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            rel = info.filename.split("/", 1)[1] if "/" in info.filename else ""
            if info.is_dir() or not _managed(rel):
                continue
            new_files[rel] = z.read(info)
    if "app/main.py" not in new_files:
        raise RuntimeError("El zip descargado no parece MonfiAnime")

    touched: list[tuple[str, bool]] = []  # (ruta, existía antes)
    try:
        for rel, content in new_files.items():
            dst = root / rel
            existed = dst.exists()
            if existed:
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, backup / rel)
            touched.append((rel, existed))
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(content)
        for rel in old_manifest - set(new_files):  # borrados en el repo
            dst = root / rel
            if dst.exists() and _managed(rel):
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(dst, backup / rel)
                touched.append((rel, True))
    except Exception:
        log.exception("Actualización a medias: restaurando")
        for rel, existed in reversed(touched):
            if existed and (backup / rel).exists():
                shutil.copy2(backup / rel, root / rel)
            elif not existed:
                (root / rel).unlink(missing_ok=True)
        raise
    manifest_path.write_text(json.dumps(sorted(new_files)), "utf-8")
    (root / "data" / "version.json").write_text(
        json.dumps({"sha": sha, "at": time.strftime("%Y-%m-%d %H:%M")}), "utf-8"
    )
    return {
        "files": len(new_files),
        "deps_changed": _digest(root / "pyproject.toml") != pyproject_before,
    }


def _install_deps(root: Path = config.ROOT) -> None:
    deps = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["dependencies"]
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    subprocess.run(
        [str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check", *deps],
        check=True, timeout=600, creationflags=_NO_WINDOW,
    )  # fmt: skip


async def _run(latest: str) -> None:
    job.clear()
    job.update(state="running", step="Descargando la actualización…", pct=10)
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=120) as c:
            r = await c.get(f"{API}/repos/{_repo()}/zipball/{latest}", headers=_headers())
            r.raise_for_status()
        job.update(step="Instalando…", pct=50)
        res = await asyncio.to_thread(apply_zip, r.content, latest)
        if res["deps_changed"]:
            job.update(step="Instalando librerías nuevas…", pct=75)
            await asyncio.to_thread(_install_deps)
        _checked.clear()
        job.update(state="done", step="Actualizado. Reiniciando…", pct=100)
        log.info("Actualizado a %s (%d ficheros)", latest[:7], res["files"])
        from app.setup import EXIT_RESTART

        asyncio.get_running_loop().call_later(1.0, os._exit, EXIT_RESTART)
    except Exception as e:  # noqa: BLE001
        log.exception("La actualización falló")
        job.update(state="error", step=f"No se pudo actualizar: {e}")


@router.get("/api/update/status")
async def update_status(request: Request, force: bool = False) -> JSONResponse:
    from app.webapp import _deny, check_request

    if (why := check_request(request, need_token=False)) is not None:
        return _deny(why)
    res = await check(request.app.state.http, force=force)
    return JSONResponse({**res, "job": job, "token": bool(os.getenv("UPDATE_TOKEN", "").strip())})


@router.post("/api/update/apply")
async def update_apply(request: Request) -> JSONResponse:
    from app.main import _spawn
    from app.webapp import _deny, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    if is_dev():
        return JSONResponse({"ok": False, "error": "Copia de desarrollo (git): actualiza con git"})
    if job.get("state") == "running":
        return JSONResponse({"ok": True})
    res = await check(request.app.state.http, force=True)
    if not res.get("latest"):
        return JSONResponse({"ok": False, "error": res.get("error", "sin respuesta")})
    _spawn(_run(res["latest"]))
    return JSONResponse({"ok": True})
