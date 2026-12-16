"""Lo común a los proveedores debrid (Real-Debrid, TorBox): interfaz, errores y elección
del fichero del episodio."""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Protocol

from app.parsing.release import parse_release

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m2ts", ".ts", ".webm", ".mov", ".wmv"}
ERR_INFRINGING = 35  # código de RD; Blocked lo lleva por compatibilidad


class DebridError(Exception):
    def __init__(self, message: str, status_code: int = 502, code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class NotCached(DebridError):
    def __init__(self, message: str, progress: float | None = None) -> None:
        super().__init__(message, 503)
        self.progress = progress  # % descargado según el proveedor


class Blocked(DebridError):
    """El proveedor no deja usar este torrent o fichero (RD: error 35, infringing_file)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, 451, ERR_INFRINGING)


class Dead(DebridError):
    """Torrent muerto, sin vídeo o sin el episodio pedido."""

    def __init__(self, message: str) -> None:
        super().__init__(message, 410)


class Unavailable(DebridError):
    """El proveedor no puede servirlo ahora (RD: error 19 persistente)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message, 503, code)


class Resolved(str):
    """Enlace directo (str) con el nombre del fichero elegido, para los subtítulos: la URL
    de TorBox no lo lleva."""

    filename: str | None = None

    def __new__(cls, url: str, filename: str | None = None) -> Resolved:
        obj = super().__new__(cls, url)
        obj.filename = filename
        return obj


class Debrid(Protocol):
    name: str

    async def resolve(self, infohash: str, ep: int | None, season: int | None) -> str:
        """Enlace directo del fichero del episodio. Lanza NotCached, Blocked, Dead,
        Unavailable o DebridError."""
        ...


def is_video(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in VIDEO_EXT


def pick_file(files: list[dict], ep: int | None, season: int | None) -> dict | None:
    """Elige el fichero del episodio entre los vídeos del torrent (`path`, `bytes`)."""
    videos = [f for f in files if is_video(f["path"])]
    if not videos:
        return None
    if ep is None or len(videos) == 1:
        return max(videos, key=lambda f: f["bytes"])

    def ok(name: str) -> bool:
        rel = parse_release(name)
        if rel.is_junk or rel.is_special or rel.is_movie or not rel.has_episode(ep) or rel.is_pack:
            return False
        return not (season is not None and rel.seasons and season not in rel.seasons)

    cands = [f for f in videos if ok(PurePosixPath(f["path"]).name)]
    if len(cands) > 1 and season is not None:
        # Packs multi-temporada: la temporada suele estar en la carpeta.
        by_path = [f for f in cands if ok(f["path"].replace("/", " "))]
        cands = by_path or cands
    return max(cands, key=lambda f: f["bytes"]) if cands else None
