"""IA local (Ollama portable): se arranca bajo demanda y se apaga sola.

Nada se queda en segundo plano: la app la "fija" mientras está abierta (latidos cada pocos
segundos) y, sin app, vive solo mientras traduce y unos minutos después. Si el servidor se
cierra, la apaga; si se cayó sin apagarla, la mata al volver a arrancar (PID en data/).
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import time
from pathlib import Path

import httpx

from app import config

log = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
APP_TIMEOUT = 45.0  # sin latido de la app en este tiempo = app cerrada
CLOSE_GRACE = 12.0  # al cerrar la ventana: margen por si solo era una recarga


class NoModel(RuntimeError):
    """Ollama está, pero sin ningún modelo: la descarga no llegó a terminar."""


def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=_NO_WINDOW,
        )
    else:  # pragma: no cover - solo para pruebas fuera de Windows
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def _is_ollama(pid: int) -> bool:
    if os.name != "nt":  # pragma: no cover
        return False
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
    ).stdout.lower()
    return "ollama" in out


def _reason(e: Exception) -> str:
    """El motivo en una frase; lo que contesta Ollama dice más que el código HTTP."""
    if isinstance(e, httpx.HTTPStatusError):
        try:
            return str(e.response.json()["error"])[:200]
        except (ValueError, KeyError, TypeError):
            return f"Ollama ha respondido {e.response.status_code}"
    if isinstance(e, httpx.TimeoutException):
        return "El modelo tarda demasiado en cargar"
    return str(e)[:200] or type(e).__name__


class AIManager:
    def __init__(
        self,
        exe: Path = config.OLLAMA_EXE,
        host: str = config.OLLAMA_HOST,
        model: str = config.OLLAMA_MODEL,
        idle_s: float = config.AI_IDLE_MINUTES * 60,
        pid_file: Path = config.DATA_DIR / "ollama.pid",
    ) -> None:
        self.exe = Path(exe)
        self.host = host
        self.url = f"http://{host}"
        self.model = model
        self.idle_s = idle_s
        self.pid_file = Path(pid_file)
        self.proc: subprocess.Popen | None = None
        self.busy = 0
        self.last_used = 0.0
        self.app_ping = 0.0
        self._had_app = False
        self.state = "off"  # off | starting | loading | ready | missing | error
        self.why = ""  # qué ha fallado, para enseñarlo en la app
        self.vram_mb: int | None = None  # se mide al arrancar Ollama (nvidia-smi)
        self.gpu_pct: int | None = None  # parte del modelo en la gráfica (/api/ps)
        self._lock = asyncio.Lock()
        self._reaper: asyncio.Task | None = None

    @property
    def available(self) -> bool:
        return self.exe.exists()

    @property
    def app_open(self) -> bool:
        return self.app_ping > 0 and time.monotonic() - self.app_ping < APP_TIMEOUT

    @property
    def small_gpu(self) -> bool:
        return (self.vram_mb or 0) < 14000

    @property
    def parallel(self) -> int:
        if config.OLLAMA_PARALLEL > 0:
            return config.OLLAMA_PARALLEL
        return 1 if self.small_gpu else 3

    def info(self) -> dict:
        return {"available": self.available, "state": self.state, "model": self.model,
                "app_open": self.app_open, "gpu_pct": self.gpu_pct, "why": self.why}  # fmt: skip

    # --- ciclo de vida -----------------------------------------------------------

    def kill_orphan(self) -> None:
        """Ollama que quedó vivo de una ejecución anterior del servidor."""
        try:
            pid = int(self.pid_file.read_text().strip())
        except (OSError, ValueError):
            return
        if _is_ollama(pid):
            log.info("IA: apago un Ollama huérfano (PID %d)", pid)
            _kill_tree(pid)
        try:
            self.pid_file.unlink(missing_ok=True)
        except OSError:
            pass

    async def is_up(self, client: httpx.AsyncClient) -> bool:
        try:
            r = await client.get(f"{self.url}/api/version", timeout=2)
            return r.status_code == 200
        except httpx.HTTPError:
            return False

    async def ensure(self, client: httpx.AsyncClient) -> None:
        """Arranca Ollama si no está encendido y espera a que responda."""
        self.last_used = time.monotonic()
        async with self._lock:
            if self.vram_mb is None:
                from app.setup import gpu

                self.vram_mb = (await asyncio.to_thread(gpu)).get("vram_mb", 0)
            if await self.is_up(client):
                if self.state in ("off", "missing", "error"):
                    self.state = "ready"
                return
            if not self.available:
                raise RuntimeError(f"No encuentro la IA local en {self.exe}")
            self.state = "starting"
            env = dict(
                os.environ,
                OLLAMA_HOST=self.host,
                OLLAMA_MODELS=str(self.exe.parent / "models"),
                OLLAMA_NUM_PARALLEL=str(self.parallel),
                OLLAMA_KEEP_ALIVE="30m",
            )
            if self.small_gpu:  # memoria justa: caché de contexto más pequeña
                env.update(OLLAMA_FLASH_ATTENTION="1", OLLAMA_KV_CACHE_TYPE="q8_0")
            self.proc = subprocess.Popen(
                [str(self.exe), "serve"],
                env=env,
                cwd=str(self.exe.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            self.pid_file.parent.mkdir(parents=True, exist_ok=True)
            self.pid_file.write_text(str(self.proc.pid))
            log.info("IA: Ollama arrancado (PID %d, %s)", self.proc.pid, self.host)
            for _ in range(60):
                await asyncio.sleep(0.5)
                if await self.is_up(client):
                    self.state = "ready"
                    return
            self.state = "error"
            raise RuntimeError("La IA local no ha arrancado en 30 s")

    async def resolve_model(self, client: httpx.AsyncClient) -> None:
        """Si el modelo configurado no está descargado pero hay otro, usa ese (p. ej. el .env
        dice gemma4:12b y en este PC solo cabe y se bajó gemma4:e4b)."""
        r = await client.get(f"{self.url}/api/tags", timeout=10)
        names = [m.get("name", "") for m in r.json().get("models", [])]
        if not names:
            raise NoModel("La descarga de la IA no llegó a terminar")
        if self.model not in names:
            pick = next((n for n in names if n.startswith("gemma")), names[0])
            log.info("IA: %s no está descargado; uso %s", self.model, pick)
            self.model = pick

    async def warm(self, client: httpx.AsyncClient) -> None:
        """Carga el modelo en la gráfica (la primera traducción sale antes)."""
        try:
            await self.ensure(client)
            await self.resolve_model(client)
            self.state = "loading"
            r = await client.post(
                f"{self.url}/api/generate",
                json={"model": self.model, "keep_alive": "30m"},
                timeout=180,
            )
            r.raise_for_status()
            self.state, self.why = "ready", ""
            await self._measure_gpu(client)
            log.info("IA: modelo %s cargado (%s%% en la gráfica, %d a la vez)",
                     self.model, self.gpu_pct, self.parallel)  # fmt: skip
        except NoModel as e:
            self.state, self.why = "missing", str(e)
            log.warning("IA: %s", e)
        except (httpx.HTTPError, RuntimeError, ValueError, OSError) as e:
            self.state, self.why = "error", _reason(e)
            log.warning("IA: no pude preparar el modelo: %s", e)

    async def _measure_gpu(self, client: httpx.AsyncClient) -> None:
        try:
            ps = (await client.get(f"{self.url}/api/ps", timeout=5)).json().get("models", [])
            m = next((x for x in ps if x.get("name") == self.model), ps[0] if ps else None)
            if m and m.get("size"):
                self.gpu_pct = round(100 * m.get("size_vram", 0) / m["size"])
        except (httpx.HTTPError, ValueError):
            pass

    def stop(self, why: str = "") -> None:
        if self.proc is None:
            self.state = "off"
            return
        if self.proc.poll() is None:
            log.info("IA: apago Ollama%s", f" ({why})" if why else "")
            _kill_tree(self.proc.pid)
        self.proc = None
        self.state = "off"
        try:
            self.pid_file.unlink(missing_ok=True)
        except OSError:
            pass

    # --- app y apagado automático -----------------------------------------------

    def ping(self) -> None:
        self.app_ping = time.monotonic()
        self._had_app = True

    def app_closed(self) -> None:
        """La app se ha cerrado: la IA se apaga en unos segundos (o al acabar lo que esté
        traduciendo). El margen evita apagarla y encenderla al recargar la página."""
        self.app_ping = time.monotonic() - APP_TIMEOUT + CLOSE_GRACE

    def tick(self) -> None:
        """Apaga la IA si no hace falta: ni app abierta, ni traducción en curso, ni uso
        reciente. Solo la que arrancamos nosotros."""
        if self._had_app and not self.app_open:
            self._had_app = False
            self.last_used = float("-inf")  # al cerrar la app no se esperan los minutos de cortesía
        if self.proc is None or self.busy or self.app_open:
            return
        if self.proc.poll() is not None:
            self.proc, self.state = None, "off"
            return
        if time.monotonic() - self.last_used >= self.idle_s:
            self.stop("sin uso")

    def start_reaper(self) -> None:
        async def loop() -> None:
            while True:
                await asyncio.sleep(10)
                try:
                    self.tick()
                except Exception:  # pragma: no cover
                    log.exception("IA: fallo en el apagado automático")

        self._reaper = asyncio.create_task(loop())

    async def close(self) -> None:
        if self._reaper:
            self._reaper.cancel()
        self.stop("servidor cerrado")
