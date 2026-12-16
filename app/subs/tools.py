"""ffprobe/ffmpeg/alass (síncronos: se llaman con asyncio.to_thread)."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path

from app import config
from app.subs.animetosho import is_spanish, track_score

log = logging.getLogger(__name__)

# pythonw no tiene consola: sin esto cada subproceso abriría una ventana.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TEXT_CODECS = {
    "ass": ".ass",
    "ssa": ".ass",
    "subrip": ".srt",
    "webvtt": ".srt",
    "mov_text": ".srt",
}


class ToolError(Exception):
    pass


def _run(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    env = dict(
        os.environ, ALASS_FFMPEG_PATH=config.FFMPEG_PATH, ALASS_FFPROBE_PATH=config.FFPROBE_PATH
    )
    try:
        p = subprocess.run(
            args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW, env=env
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ToolError(f"{Path(args[0]).name}: {e}") from e
    if p.returncode != 0:
        out = (p.stderr or p.stdout).decode("utf-8", "replace")
        err = " | ".join(x.strip() for x in out.splitlines() if "error" in x or "caused by" in x)
        raise ToolError(f"{Path(args[0]).name} salió con {p.returncode}: {err[-400:]}")
    return p


def probe_streams(url: str) -> list[dict]:
    p = _run(
        [config.FFPROBE_PATH, "-v", "error", "-show_entries",
         "stream=index,codec_type,codec_name:stream_tags=language,title:stream_disposition=forced",
         "-of", "json", url],
        timeout=30,
    )  # fmt: skip
    return json.loads(p.stdout).get("streams", [])


def pick_reference(streams: list[dict]) -> tuple[int, str] | None:
    """(índice, extensión) de la mejor pista inglesa de texto."""
    best = None
    for s in streams:
        ext = _TEXT_CODECS.get(s.get("codec_name", ""))
        if s.get("codec_type") != "subtitle" or ext is None:
            continue
        tags = s.get("tags") or {}
        forced = bool((s.get("disposition") or {}).get("forced"))
        score = track_score(tags.get("language"), tags.get("title"), forced)
        if score is not None and (best is None or score > best[0]):
            best = (score, s["index"], ext)
    return (best[1], best[2]) if best else None


def pick_spanish(streams: list[dict]) -> tuple[int, str | None] | None:
    """(índice, extensión) de una pista española incluida en el vídeo; extensión None si es
    de imagen (PGS: se ve en el reproductor pero no se puede servir como SRT)."""
    best = None
    for s in streams:
        tags = s.get("tags") or {}
        if s.get("codec_type") != "subtitle" or not is_spanish(
            tags.get("language"), tags.get("title")
        ):
            continue
        ext = _TEXT_CODECS.get(s.get("codec_name", ""))
        if best is None or (best[1] is None and ext is not None):
            best = (s["index"], ext)
    return best


def es_summary(streams: list[dict]) -> tuple[bool, list[str]]:
    """(¿hay pista española?, idiomas de las pistas de subtítulos) para la caché `tracks`."""
    langs = [
        (s.get("tags") or {}).get("language") or (s.get("tags") or {}).get("title") or "?"
        for s in streams
        if s.get("codec_type") == "subtitle"
    ]
    return pick_spanish(streams) is not None, langs


def pick_audio(streams: list[dict]) -> int | None:
    """Pista de audio para sincronizar por voz: la japonesa si la hay."""
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    for s in audio:
        if (s.get("tags") or {}).get("language", "").lower() in ("jpn", "ja"):
            return s["index"]
    return audio[0]["index"] if audio else None


def extract(url: str, index: int, out: Path) -> None:
    """Copia una pista (subs o audio) a un fichero. Lee el vídeo entero (los subs van
    intercalados), así que tarda lo que la descarga."""
    codec = ["-c", "copy"] if out.suffix in (".ass", ".mka") else ["-c:s", "srt"]
    _run(
        [
            config.FFMPEG_PATH,
            "-v",
            "error",
            "-y",
            "-i",
            url,
            "-map",
            f"0:{index}",
            *codec,
            str(out),
        ],
        timeout=config.SUBS_EXTRACT_TIMEOUT,
    )


def decode_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def to_srt(data: bytes, out: Path) -> None:
    """Normaliza un subtítulo descargado a SRT UTF-8 (convierte ASS/VTT con ffmpeg)."""
    text = decode_text(data).replace("\r\n", "\n")
    if "[Script Info]" in text[:2000]:
        ext = ".ass"
    elif text.lstrip().startswith("WEBVTT"):
        ext = ".vtt"
    else:
        out.write_text(text, encoding="utf-8", newline="")
        return
    tmp = out.with_suffix(ext)
    tmp.write_text(text, encoding="utf-8", newline="")
    try:
        _run([config.FFMPEG_PATH, "-v", "error", "-y", "-i", str(tmp), str(out)], timeout=30)
    finally:
        tmp.unlink(missing_ok=True)


def alass(reference: Path, incorrect: Path, out: Path) -> str:
    """Sincroniza `incorrect` contra `reference` (subtítulo o audio). Devuelve el resumen
    de desplazamientos que imprime alass."""
    # Con audio, la adivinación de fps de alass falla (medido: desfases crecientes de hasta
    # 52 s); sin ella recupera bien los cortes. Contra subtítulos da igual.
    fps = ["--disable-fps-guessing"] if reference.suffix == ".mka" else []
    p = _run([config.ALASS_PATH, *fps, str(reference), str(incorrect), str(out)], timeout=180)
    if not out.exists():
        raise ToolError("alass no generó salida")
    text = p.stdout.decode("utf-8", "replace")
    return "; ".join(re.findall(r"shifted block of .*", text))
