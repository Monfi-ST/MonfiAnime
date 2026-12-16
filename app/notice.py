"""Vídeos cortos de aviso (fondo negro, texto grande) para cuando /resolve no puede reproducir:
Stremio se queda cargando sin explicación ante un error HTTP; un vídeo sí lo enseña."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path

from app import config
from app.debrid.realdebrid import Blocked, Dead, NotCached, RDError, Unavailable
from app.probe_store import ProbeStatus
from app.subs import tools

log = logging.getLogger(__name__)

DURATION = 10
_locks: dict[str, asyncio.Lock] = {}


@dataclass(frozen=True)
class Notice:
    title: str
    subtitle: str = ""
    detail: str = ""

    @property
    def key(self) -> str:
        text = f"{self.title}\n{self.subtitle}\n{self.detail}"
        return hashlib.sha1(text.encode()).hexdigest()[:16]


TRY_OTHER = "Prueba otro de la lista"


def downloading(progress: float | None) -> Notice:
    pct = int((progress or 0) // 10 * 10)  # redondeado a 10 (hacia abajo: nunca "100 %")
    return Notice(f"Descargando en Real-Debrid: {pct} %", "Vuelve en un rato")


def for_status(status: ProbeStatus, detail: str = "") -> Notice:
    if status == ProbeStatus.BLOCKED:
        return Notice("Real-Debrid ha bloqueado este torrent", TRY_OTHER)
    if status == ProbeStatus.DEAD:
        return Notice("Torrent muerto o sin este episodio", TRY_OTHER, detail)
    if status == ProbeStatus.UNAVAILABLE:
        return Notice("Real-Debrid no puede servirlo ahora", "Prueba otro o vuelve más tarde")
    return downloading(None)


def for_error(e: RDError) -> Notice:
    if isinstance(e, NotCached):
        return downloading(e.progress)
    if isinstance(e, Blocked):
        return for_status(ProbeStatus.BLOCKED)
    if isinstance(e, Dead):
        return for_status(ProbeStatus.DEAD, str(e))
    if isinstance(e, Unavailable):
        return for_status(ProbeStatus.UNAVAILABLE)
    return Notice("Error de Real-Debrid", "Prueba de nuevo en un momento", str(e))


def _esc(path: Path) -> str:
    """Ruta para una opción de filtro de ffmpeg (los ':' de "C:" separan opciones)."""
    return str(path).replace("\\", "/").replace(":", "\\:")


# (texto, ancho de ajuste en caracteres, fuente, tamaño, color)
def _lines(n: Notice) -> list[tuple[str, str, int, str]]:
    out = []
    for text, width, font, size, color in (
        (n.title, 36, config.NOTICE_FONT_BOLD, 64, "white"),
        (n.subtitle, 44, config.NOTICE_FONT, 46, "white"),
        (n.detail, 72, config.NOTICE_FONT, 28, "gray"),
    ):
        out += [(line, font, size, color) for line in textwrap.wrap(text, width)]
    return out


def render(n: Notice, out: Path) -> None:
    lines = _lines(n)
    gap = 24
    total = sum(size for _, _, size, _ in lines) + gap * (len(lines) - 1)
    with tempfile.TemporaryDirectory() as tmp:
        filters, y = [], f"(h-{total})/2"
        for i, (line, font, size, color) in enumerate(lines):
            txt = Path(tmp) / f"{i}.txt"
            txt.write_text(line, encoding="utf-8")
            filters.append(
                f"drawtext=fontfile='{_esc(Path(font))}':textfile='{_esc(txt)}':expansion=none"
                f":fontcolor={color}:fontsize={size}:x=(w-text_w)/2:y={y}"
            )
            y += f"+{size + gap}"
        tmp_out = out.with_name(f"tmp-{out.name}")
        tools._run(
            [
                config.FFMPEG_PATH, "-hide_banner", "-v", "error", "-y",
                "-f", "lavfi", "-i", f"color=c=black:s=1280x720:r=25:d={DURATION}",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-vf", ",".join(filters),
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", str(DURATION),
                "-movflags", "+faststart", str(tmp_out),
            ],
            timeout=60,
        )  # fmt: skip
        tmp_out.replace(out)


async def video_for(n: Notice) -> Path | None:
    """Ruta del vídeo (lo genera la primera vez); None si ffmpeg falla."""
    path = config.NOTICE_DIR / f"{n.key}.mp4"
    async with _locks.setdefault(n.key, asyncio.Lock()):
        if path.exists():
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            await asyncio.to_thread(render, n, path)
        except tools.ToolError as e:
            log.warning("No pude generar el vídeo de aviso %r: %s", n.title, e)
            return None
        log.info("Vídeo de aviso generado: %s (%s)", path.name, n.title)
        return path
