"""Leer y guardar lo tuyo (vistos, listas, opciones) sin perderlo nunca.

Un antivirus o una copia de seguridad pueden tener el fichero cogido un instante. Antes eso se
leía como "no hay nada" y el siguiente guardado lo machacaba todo. Ahora se reintenta, y si no
hay manera se da error en vez de inventar un vacío. Una vez al día se guarda una copia (.bak);
si el fichero aparece dañado, se vuelve a ella.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path

log = logging.getLogger("monfianime.files")
TRIES, WAIT_S = 6, 0.05
BACKUP_EVERY_S = 86400


def backup_of(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _retry(fn):  # noqa: ANN001, ANN202
    for n in range(TRIES):
        try:
            return fn()
        except FileNotFoundError:
            raise
        except OSError:  # cogido por otro programa
            if n == TRIES - 1:
                raise
            time.sleep(WAIT_S * (n + 1))


def _read(path: Path) -> dict:
    data = json.loads(_retry(lambda: path.read_text("utf-8")))
    if not isinstance(data, dict):
        raise ValueError("no es un objeto")
    return data


def load_json(path: Path) -> dict:
    """{} solo si de verdad no existe. Dañado → la copia. Bloqueado → OSError."""
    try:
        return _read(path)
    except FileNotFoundError:
        broken = False
    except ValueError:
        broken = True
    try:
        data = _read(backup_of(path))
    except (FileNotFoundError, ValueError):
        data = {}
    if broken:
        log.error("%s está dañado: recupero la copia (%d entradas)", path.name, len(data))
        _retry(lambda: path.replace(path.with_name(path.name + ".roto")))
    if data:
        save_json(path, data)
    return data


def save_json(path: Path, data: dict, indent: int | None = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bak = backup_of(path)
    try:
        if path.exists() and (
            not bak.exists() or time.time() - bak.stat().st_mtime > BACKUP_EVERY_S
        ):
            _read(path)  # una copia de algo dañado no sirve
            shutil.copyfile(path, bak)
    except (OSError, ValueError) as e:
        log.warning("Sin copia de %s: %s", path.name, e)
    tmp = path.with_suffix(".tmp")
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    _retry(lambda: tmp.write_text(text, "utf-8"))
    _retry(lambda: tmp.replace(path))
