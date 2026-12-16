"""Arranca el servidor: `python -m app` (o `pythonw -m app` sin ventana)."""

from __future__ import annotations

import csv
import logging
import os
import socket
import subprocess
import sys

import uvicorn

from app import config
from app.logs import setup_logging

EXIT_PORT_BUSY = 3
log = logging.getLogger("monfianime")


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def _run(cmd: list[str]) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True, timeout=10, creationflags=flags
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def port_owner(port: int) -> str:
    """'PID 1234 (python.exe)' del proceso que escucha en el puerto (Windows), o '?'."""
    for line in _run(["netstat", "-ano", "-p", "TCP"]).splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
            pid = parts[4]
            rows = list(
                csv.reader(
                    _run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]).splitlines()
                )
            )
            name = rows[0][0] if rows and rows[0] else "?"
            return f"PID {pid} ({name})"
    return "?"


def main() -> int:
    setup_logging("addon.log")
    if not port_is_free(config.HOST, config.PORT):
        log.error(
            "Puerto %d ocupado por %s. ¿Otra instancia de MonfiAnime? "
            "Usa 'Reiniciar MonfiAnime' o cierra ese proceso.",
            config.PORT,
            port_owner(config.PORT),
        )
        return EXIT_PORT_BUSY
    config.DATA_DIR.mkdir(exist_ok=True)
    pid_file = config.DATA_DIR / "server.pid"
    pid_file.write_text(str(os.getpid()))
    log.info(
        "MonfiAnime escuchando en http://%s:%d (PID %d)", config.HOST, config.PORT, os.getpid()
    )
    try:
        uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, log_config=None)
    finally:
        pid_file.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
