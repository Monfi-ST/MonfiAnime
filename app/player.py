"""Tu MPV: abrirlo con el enlace directo y añadirle subtítulos por IPC (tubería con nombre),
también cuando están listos más tarde (la traducción con IA tarda un poco)."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import subprocess
from pathlib import Path

from app import config

log = logging.getLogger(__name__)

_ids = itertools.count(1)
NEXT_SCRIPT = config.ROOT / "mpv" / "monfi-next.lua"
SPANISH = {"spa", "es", "es-es", "es-419", "esp", "spanish"}


class Player:
    def __init__(self, path: str | None = None, pipe: str = config.MPV_PIPE) -> None:
        path = path or config.MPV_PATH
        self.pipe = pipe
        self.proc: subprocess.Popen | None = None
        self.spanish = "castellano"  # castellano | latino | any
        # Un mpv.conf puede fijar su propia tubería (incluso en un perfil por plataforma, que
        # gana a la línea de comandos): se prueba la nuestra y luego las del mpv.conf.
        self.path = path
        self.pipes = [pipe, *conf_pipes(Path(path).parent)] if path else [pipe]

    @property
    def available(self) -> bool:
        if not self.path and config.MPV_PATH:  # instalado después (asistente)
            self.path = config.MPV_PATH
            self.pipes = [self.pipes[0], *conf_pipes(Path(self.path).parent)]
        try:
            return bool(self.path) and Path(self.path).exists()
        except OSError:  # disco desconectado o sin permiso
            return False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _request(self, command: list, read: bool = True) -> dict | None:
        """Un comando por la tubería de mpv; devuelve su respuesta (o None si no hay mpv)."""
        rid = next(_ids)
        for pipe in self.pipes:
            try:
                f = open(pipe, "r+b", buffering=0)  # noqa: SIM115
            except OSError:
                continue
            if pipe != self.pipes[0]:
                self.pipes.remove(pipe)
                self.pipes.insert(0, pipe)
            break
        else:
            return None
        try:
            with f:
                f.write((json.dumps({"command": command, "request_id": rid}) + "\n").encode())
                if not read:
                    return {"error": "success"}
                buf = b""
                for _ in range(400):  # mpv también manda eventos: se descartan
                    chunk = f.read(65536)
                    if not chunk:
                        return None
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    for line in lines:
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        if msg.get("request_id") == rid:
                            return msg
        except OSError:
            return None
        return None

    async def command(self, *args: object, read: bool = True) -> dict | None:
        return await asyncio.to_thread(self._request, list(args), read)

    async def play(
        self, url: str, title: str, paused: bool = False, start: float | None = None
    ) -> None:
        """Cierra el mpv anterior de MonfiAnime (si lo hay) y abre uno nuevo."""
        if not self.available:
            raise RuntimeError(f"No encuentro MPV en {self.path} (MPV_PATH en .env)")
        await self.command("quit", read=False)
        if self.running:
            try:
                await asyncio.to_thread(self.proc.wait, 3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        args = [
            self.path,
            url,
            f"--force-media-title={title}",
            f"--input-ipc-server={self.pipe}",
            "--force-window=immediate",
            f"--script={NEXT_SCRIPT}",
        ]
        if paused:  # se reanuda cuando están los subs (o con el espacio)
            args.append("--pause")
        if start:  # donde lo dejaste
            args.append(f"--start={start:.0f}")
        if (cfg := own_config_dir(Path(self.path))) is not None:
            args.append(f"--config-dir={cfg}")
        flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        self.proc = subprocess.Popen(args, cwd=str(Path(self.path).parent), creationflags=flags)
        log.info("MPV abierto (PID %d): %s", self.proc.pid, title)

    async def load(
        self, url: str, title: str, paused: bool = False, start: float | None = None
    ) -> bool:
        """Cambia de vídeo en la ventana abierta (siguiente episodio): sin cerrarla ni salir
        de pantalla completa."""
        await self.command("set_property", "force-media-title", title)
        await self.command("set_property", "start", f"{start:.0f}" if start else "none")
        await self.command("set_property", "pause", paused)
        res = await self.command("loadfile", url, "replace")
        if not res or res.get("error") != "success":
            return False
        for _ in range(40):  # hasta que las pistas que se consulten sean ya las del nuevo
            path = await self.command("get_property", "path")
            if path and path.get("data") == url:
                # En el último fotograma MPV se vuelve a pausar solo: hay que decirlo otra vez.
                await self.command("set_property", "pause", paused)
                log.info("MPV: siguiente vídeo: %s", title)
                return True
            await asyncio.sleep(0.25)
        return False

    async def offer_next(self, ep: int, auto: bool) -> None:
        """Le dice al script de MPV que el siguiente episodio está listo."""
        await self.command("script-message", "monfi-next", str(ep), "yes" if auto else "no")

    async def wants_next(self) -> bool:
        r = await self.command("get_property", "user-data/monfi/next")
        return bool(r and r.get("data") == "go")

    async def reload_sub(self, path: Path) -> bool:
        """Vuelve a leer un subtítulo que ha crecido (solo si sigue puesto: no cambia la pista
        que hayas elegido tú)."""
        res = await self.command("get_property", "track-list")
        for t in (res or {}).get("data") or []:
            name = Path(str(t.get("external-filename") or "")).name
            if t.get("type") == "sub" and t.get("selected") and name == path.name:
                r = await self.command("sub-reload", t["id"])
                return bool(r and r.get("error") == "success")
        return False

    async def add_sub(self, path: Path, label: str, tries: int = 20) -> bool:
        """Añade y selecciona un subtítulo. Reintenta mientras mpv arranca/carga el vídeo."""
        for _ in range(tries):
            if not self.running and self.proc is not None:
                return False
            res = await self.command("sub-add", str(path), "select", label, "spa")
            if res and res.get("error") == "success":
                log.info("MPV: subtítulo %s añadido", label)
                return True
            await asyncio.sleep(1.5)
        log.warning("MPV: no pude añadir el subtítulo %s", path)
        return False

    async def select_spanish(self, tries: int = 20) -> bool:
        """Si el vídeo ya trae una pista de subtítulos en español, la selecciona (sin tener
        que extraerla). Prefiere castellano a latino."""
        for _ in range(tries):
            res = await self.command("get_property", "track-list")
            tracks = (res or {}).get("data") or []
            subs = [t for t in tracks if t.get("type") == "sub"]
            if subs:
                es = [t for t in subs if (t.get("lang") or "").lower() in SPANISH]
                if not es:
                    return False

                def score(t: dict) -> tuple:
                    title = (t.get("title") or "").lower()
                    latino = any(x in title for x in ("lat", "419", "méx", "mex"))
                    latino = latino or (t.get("lang") or "").lower() == "es-419"
                    pref = {"castellano": latino, "latino": not latino}.get(self.spanish, False)
                    return (pref, bool(t.get("forced")))

                best = sorted(es, key=score)[0]
                res = await self.command("set_property", "sid", best["id"])
                ok = bool(res and res.get("error") == "success")
                if ok:
                    log.info("MPV: pista española del vídeo seleccionada (%s)", best.get("title"))
                return ok
            await asyncio.sleep(1.5)
        return False

    async def select_spanish_audio(self, tries: int = 20) -> bool:
        """Pone el audio en español si el vídeo lo trae (castellano o latino según la opción)."""
        for _ in range(tries):
            res = await self.command("get_property", "track-list")
            tracks = [t for t in (res or {}).get("data") or [] if t.get("type") == "audio"]
            if tracks:
                es = [t for t in tracks if (t.get("lang") or "").lower() in SPANISH]
                if not es:
                    return False

                def score(t: dict) -> bool:
                    title = (t.get("title") or "").lower()
                    latino = any(x in title for x in ("lat", "419", "méx", "mex"))
                    latino = latino or (t.get("lang") or "").lower() == "es-419"
                    return {"castellano": latino, "latino": not latino}.get(self.spanish, False)

                best = sorted(es, key=score)[0]
                res = await self.command("set_property", "aid", best["id"])
                log.info("MPV: audio en español (%s)", best.get("title") or best.get("lang"))
                return bool(res and res.get("error") == "success")
            await asyncio.sleep(1.5)
        return False

    async def position(self) -> tuple[float, float] | None:
        """(segundo actual, duración) del vídeo abierto, o None si no se sabe."""
        pos = await self.command("get_property", "time-pos")
        dur = await self.command("get_property", "duration")
        try:
            return float(pos["data"]), float(dur["data"])
        except (TypeError, KeyError, ValueError):
            return None

    async def is_paused(self) -> bool | None:
        """None si MPV aún no contesta (se está abriendo)."""
        r = await self.command("get_property", "pause")
        return r.get("data") if r else None

    async def resume(self) -> None:
        await self.command("set_property", "pause", False)

    async def osd(self, text: str, ms: int = 4000) -> None:
        await self.command("show-text", text, ms, read=False)


def own_config_dir(mpv_exe: Path) -> Path | None:  # noqa: ARG001
    """Perfil de MonfiAnime (tools/mpv-config) si está instalado. Con --config-dir, MPV ignora
    cualquier otra configuración (portable_config, %APPDATA%\\mpv) solo en lo que abre
    MonfiAnime: el MPV y la configuración del usuario no se tocan."""
    return config.MPV_CONFIG_DIR if (config.MPV_CONFIG_DIR / "mpv.conf").exists() else None


def conf_pipes(mpv_dir: Path) -> list[str]:
    """Valores de input-ipc-server del mpv.conf del MPV portable (o del de usuario)."""
    out = []
    appdata = os.environ.get("APPDATA", "")
    confs = [mpv_dir / "portable_config" / "mpv.conf", Path(appdata) / "mpv" / "mpv.conf"]
    if (own := own_config_dir(mpv_dir / "mpv.exe")) is not None:
        confs.insert(0, own / "mpv.conf")
    for conf in confs:
        try:
            text = conf.read_text("utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            key, _, val = line.strip().partition("=")
            if key.strip() == "input-ipc-server" and val.strip().startswith("\\\\.\\pipe"):
                out.append(val.strip())
    return out


def find_browser() -> str | None:
    """Edge (o Chrome) para abrir la app en una ventana propia sin barras."""
    pf = [os.environ.get(k, "") for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for base in pf:
        for rel in (
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
        ):
            p = Path(base) / rel
            if base and p.exists():
                return str(p)
    return None
