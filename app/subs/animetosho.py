"""AnimeTosho: pistas de subtítulos ya extraídas de los torrents de Nyaa (por infohash).

Sirve para sacar la referencia inglesa del fichero que se reproduce sin leerlo entero desde
RD (medido: 0,4 s frente a 15 s con ffmpeg para un MKV de 232 MB).

Ojo (2026-10-06): AnimeTosho no procesa nada nuevo desde principios de mayo de 2026 y avisa
de que el feed se cerrará pronto; lo posterior da 404 (en ~1,4 s). Corta ráfagas con 429.
Es solo un atajo: si no está, ffprobe/ffmpeg sobre el enlace.
"""

from __future__ import annotations

import logging
import lzma
import time
from pathlib import PurePosixPath

import httpx

log = logging.getLogger(__name__)

FEED = "https://feed.animetosho.org/json"
ATTACH = "https://storage.animetosho.org/attach/{:08x}/file.xz"
DOWN_S = 6 * 3600
_down_until = 0.0
_TEXT_CODECS = {"ASS": ".ass", "SSA": ".ass", "SRT": ".srt", "SUBRIP": ".srt"}


SPANISH_LANGS = {"spa", "es", "esp", "es-es", "es-419", "es-la"}
_SPANISH_NAME = ("español", "espanol", "spanish", "castellano", "latino")


def is_spanish(lang: str | None, name: str | None) -> bool:
    if (lang or "").lower() in SPANISH_LANGS:
        return True
    n = (name or "").lower()
    return any(w in n for w in _SPANISH_NAME)


async def file_tracks(client: httpx.AsyncClient, infohash: str, filename: str) -> list[dict] | None:
    """Pistas (`attachments`) del fichero que se reproduce; None si AnimeTosho no lo tiene."""
    global _down_until
    if time.monotonic() < _down_until:
        return None
    try:
        r = await client.get(FEED, params={"show": "torrent", "btih": infohash}, timeout=5)
    except httpx.TransportError:  # dic 2026: el dominio ya no resuelve; no insistir
        _down_until = time.monotonic() + DOWN_S
        raise
    if r.status_code == 404:
        return None
    r.raise_for_status()
    data = r.json() or {}
    base = PurePosixPath(filename).name.lower()
    files = [
        f for f in data.get("files") or [] if PurePosixPath(f["filename"]).name.lower() == base
    ]
    if not files or not files[0].get("processed", 1):
        return None
    return files[0].get("attachments") or []


def spanish_track(attachments: list[dict]) -> tuple[int, str | None] | None:
    """(id, extensión) de una pista española; extensión None si es de imagen (PGS)."""
    best = None
    for a in attachments:
        info = a.get("info") or {}
        if a.get("type") != "subtitle" or not is_spanish(info.get("lang"), info.get("name")):
            continue
        ext = _TEXT_CODECS.get((info.get("codec") or "").upper())
        if best is None or (best[1] is None and ext is not None):
            best = (a["id"], ext)
    return best


async def download_track(client: httpx.AsyncClient, attach_id: int) -> bytes:
    r = await client.get(ATTACH.format(attach_id), timeout=20)
    r.raise_for_status()
    return lzma.decompress(r.content)


def track_score(lang: str | None, name: str | None, forced: bool = False) -> int | None:
    """Puntuación de una pista como referencia inglesa (None = no vale). Mejor la completa
    que la de carteles/canciones."""
    if (lang or "").lower() not in ("eng", "en"):
        return None
    n = (name or "").lower()
    score = 0
    if "full" in n or "dialog" in n:
        score += 2
    if forced or any(w in n for w in ("sign", "song", "forced")):
        score -= 3
    return score


async def english_track(
    client: httpx.AsyncClient, infohash: str, filename: str
) -> tuple[bytes, str] | None:
    """(contenido, extensión) de la mejor pista inglesa de texto del fichero, o None."""
    attachments = await file_tracks(client, infohash, filename)
    if not attachments:
        return None
    best = None
    for a in attachments:
        info = a.get("info") or {}
        ext = _TEXT_CODECS.get((info.get("codec") or "").upper())
        if a.get("type") != "subtitle" or ext is None:
            continue
        score = track_score(info.get("lang"), info.get("name"), bool(info.get("forced")))
        if score is not None and (best is None or score > best[0]):
            best = (score, a["id"], ext, info.get("name"))
    if best is None:
        return None
    data = await download_track(client, best[1])
    log.info("AnimeTosho: referencia '%s' de %s", best[3], PurePosixPath(filename).name.lower())
    return data, best[2]
