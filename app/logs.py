"""Logging a fichero con rotación (y a consola si existe; con pythonw no hay)."""

from __future__ import annotations

import logging
import re
import sys
from logging.handlers import RotatingFileHandler

from app import config

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
# httpx registra la URL completa: en TorBox (requestdl) y en sus enlaces del CDN el `token`
# es la clave de la API. `code` es el de un solo uso con el que vuelve Google.
_SECRET = re.compile(r"(?i)\b(token=|code=)[^&\s\"']+")


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if _SECRET.search(msg):
            record.msg = _SECRET.sub(r"\1***", msg)
            record.args = None
        return True


def setup_logging(filename: str) -> None:
    config.LOG_DIR.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            config.LOG_DIR / filename, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    for h in handlers:
        h.addFilter(RedactSecrets())
    logging.basicConfig(level=logging.INFO, format=FORMAT, handlers=handlers, force=True)
