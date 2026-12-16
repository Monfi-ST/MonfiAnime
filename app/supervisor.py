"""Supervisor: arranca el servidor como proceso hijo y lo relanza si muere.

`pythonw -m app.supervisor` (lo usa la tarea programada). El reinicio de la tarea
programada de Windows solo actúa si la tarea no llega a arrancar, por eso hace falta esto.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable

from app import config
from app.__main__ import EXIT_PORT_BUSY
from app.logs import setup_logging

EXIT_RESTART = 75  # el servidor pide que lo relancen (app/setup.py)

log = logging.getLogger("monfianime.supervisor")

PID_FILE = config.DATA_DIR / "supervisor.pid"
MAX_PORT_BUSY = 3
PORT_BUSY_WAIT = 10.0
BACKOFF_START = 5.0
BACKOFF_MAX = 60.0
STABLE_AFTER = 60.0  # si el hijo vivió más que esto, el backoff vuelve a empezar


def spawn_server() -> int:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen([sys.executable, "-m", "app"], cwd=config.ROOT, creationflags=flags)
    return proc.wait()


def supervise(
    spawn: Callable[[], int] = spawn_server,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    backoff = BACKOFF_START
    busy = 0
    while True:
        started = clock()
        code = spawn()
        if code == 0:
            log.info("El servidor terminó normalmente; supervisor detenido")
            return 0
        if code == EXIT_PORT_BUSY:
            busy += 1
            if busy >= MAX_PORT_BUSY:
                log.error(
                    "Puerto %d ocupado %d veces seguidas; me detengo. Mira logs/addon.log",
                    config.PORT,
                    busy,
                )
                return EXIT_PORT_BUSY
            sleep(PORT_BUSY_WAIT)
            continue
        busy = 0
        if code == EXIT_RESTART:  # reinicio pedido (p.ej. tras guardar la configuración)
            log.info("Reinicio pedido por el servidor")
            sleep(0.5)
            continue
        if clock() - started > STABLE_AFTER:
            backoff = BACKOFF_START
        log.warning("El servidor murió (código %s); reinicio en %.0f s", code, backoff)
        sleep(backoff)
        backoff = min(backoff * 2, BACKOFF_MAX)


def main() -> int:
    setup_logging("supervisor.log")
    config.DATA_DIR.mkdir(exist_ok=True)
    PID_FILE.write_text(str(os.getpid()))
    log.info("Supervisor iniciado (PID %d)", os.getpid())
    try:
        return supervise()
    finally:
        PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
