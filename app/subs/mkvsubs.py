"""Sacar pistas de subtítulos de un MKV remoto leyendo solo los trozos donde están.

Los subs van intercalados con el vídeo, así que ffmpeg tiene que descargarlo entero. Pero
mkvmerge y ffmpeg apuntan en el índice (Cues) la posición exacta de cada línea, así que se
pueden pedir solo esos trozos por HTTP. Con una conexión rápida sale mejor leer también los
huecos (cada petición tiene su espera): se mide y se decide. Además se va entregando lo leído
en orden, para empezar a traducir antes de acabar.
Si el fichero no es MKV o el índice no trae los subs, NoIndex → se usa ffmpeg como siempre.
"""

from __future__ import annotations

import logging
import time
import zlib
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

EBML, SEGMENT = 0x1A45DFA3, 0x18538067
SEEK_HEAD, SEEK, SEEK_ID, SEEK_POS = 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
INFO, TIME_SCALE = 0x1549A966, 0x2AD7B1
TRACKS, TRACK, TRACK_NUM, CODEC_ID, CODEC_PRIV = 0x1654AE6B, 0xAE, 0xD7, 0x86, 0x63A2
ENCODINGS, ENCODING, ENC_SCOPE, COMPRESSION, COMP_ALGO, COMP_SET = (
    0x6D80, 0x6240, 0x5032, 0x5034, 0x4254, 0x4255)  # fmt: skip
CUES, CUE, CUE_TIME, CUE_POSITIONS = 0x1C53BB6B, 0xBB, 0xB3, 0xB7
CUE_TRACK, CUE_CLUSTER, CUE_REL, CUE_DUR = 0xF7, 0xF1, 0xF0, 0xB2
BLOCK_GROUP, BLOCK, BLOCK_DUR, SIMPLE_BLOCK = 0xA0, 0xA1, 0x9B, 0xA3
CLUSTER = 0x1F43B675

HEAD = 256 * 1024
CHUNK = 6 * 1024  # una línea de subs cabe de sobra; si no, se pide lo que falte
# Medido (22-12-2026) en el CDN de TorBox: ~0,27 s por petición y ~45 MB/s de corrido; con 4
# conexiones o más corta a menudo (con 12, siempre) y no admite varios rangos por petición. Por
# eso un hueco se salta solo si leerlo cuesta más que otra petición (JOIN según lo medido).
WORKERS = 2
MAX_RANGE = 48 * 1024 * 1024  # trozos acotados: lo primero se puede traducir ya
PROBE = 4 * 1024 * 1024
MAX_DROPS = 6  # cortando sin parar, ffmpeg es mejor
TRIES = 5
MAX_SECONDS = 240


OnPart = Callable[[dict[int, str], float], None]


class NoIndex(Exception):
    """No se puede sacar por el índice (no es un MKV con los subs indexados)."""


def _vint(b: bytes, i: int, keep_marker: bool = False) -> tuple[int, int]:
    first = b[i]
    if not first:
        raise NoIndex("EBML no válido")
    n = 9 - first.bit_length()
    v = int.from_bytes(b[i : i + n], "big")
    if len(b) < i + n:
        raise IndexError
    if not keep_marker:
        v &= (1 << (7 * n)) - 1
        if v == (1 << (7 * n)) - 1:
            v = -1  # tamaño desconocido
    return v, i + n


def _elements(b: bytes, i: int = 0, end: int | None = None):  # noqa: ANN202
    """(id, inicio, fin) de los elementos completos que hay en `b`."""
    end = len(b) if end is None else end
    while i < end:
        try:
            eid, i = _vint(b, i, True)
            size, i = _vint(b, i)
        except IndexError:
            return
        if size < 0 or i + size > end:
            return
        yield eid, i, i + size
        i += size


def _uint(b: bytes) -> int:
    return int.from_bytes(b, "big")


@dataclass
class _Track:
    codec: str = ""
    private: bytes = b""
    algo: int | None = None  # compresión del contenido: 0 zlib, 3 cabecera quitada
    settings: bytes = b""
    scope: int = 1

    def data(self, raw: bytes) -> bytes:
        return self._undo(raw) if self.scope & 1 else raw

    def header(self) -> bytes:
        return self._undo(self.private) if self.scope & 2 else self.private

    def _undo(self, raw: bytes) -> bytes:
        if self.algo is None:
            return raw
        if self.algo == 0:
            return zlib.decompress(raw)
        if self.algo == 3:
            return self.settings + raw
        raise NoIndex(f"compresión {self.algo} no soportada")


@dataclass
class _Remote:
    client: httpx.Client
    url: str
    size: int = 0
    read: int = 0
    requests: int = 0
    head: bytes = field(default=b"", repr=False)
    drops: int = 0
    started: float = field(default_factory=time.monotonic)

    def get(self, start: int, length: int) -> bytes:
        if start + length <= len(self.head):
            return self.head[start : start + length]
        last: Exception | None = None
        for n in range(TRIES):
            if time.monotonic() - self.started > MAX_SECONDS:
                raise NoIndex("demasiado lento")
            if n:
                self.drops += 1
                if self.drops > MAX_DROPS:
                    raise NoIndex("el servidor corta las conexiones")
                time.sleep(0.25 * 2**n)
            try:
                head = {"Range": f"bytes={start}-{start + length - 1}"}
                with self.client.stream("GET", self.url, headers=head) as r:
                    # Sin fiarse: puede mandar el vídeo entero (TorBox lo hace si se pide 1 byte).
                    if int(r.headers.get("content-length", 0)) <= length:
                        r.read()
                    elif r.status_code == 206:
                        raise NoIndex("el servidor manda más de lo pedido")
            except httpx.HTTPError as e:
                last = e
                continue
            if r.status_code == 206:
                self.url = str(r.url)  # ya sin redirecciones
                self.read += len(r.content)
                self.requests += 1
                if not self.size:
                    self.size = int(r.headers.get("content-range", "/0").rsplit("/", 1)[-1] or 0)
                return r.content
            if r.status_code == 200:
                raise NoIndex("el servidor no admite rangos")
            last = NoIndex(f"HTTP {r.status_code}")
        raise NoIndex(str(last))


def _parse_tracks(b: bytes) -> dict[int, _Track]:
    """Por posición en la lista (0, 1, 2…), que es el índice que da ffprobe."""
    out: dict[int, tuple[int, _Track]] = {}
    for n, (_, s, e) in enumerate(x for x in _elements(b) if x[0] == TRACK):
        t, num = _Track(), 0
        for eid, i, j in _elements(b, s, e):
            v = b[i:j]
            if eid == TRACK_NUM:
                num = _uint(v)
            elif eid == CODEC_ID:
                t.codec = v.decode("ascii", "replace").rstrip("\0")
            elif eid == CODEC_PRIV:
                t.private = v
            elif eid == ENCODINGS:
                encs = [x for x in _elements(v) if x[0] == ENCODING]
                if len(encs) > 1:
                    t.algo = -1
                for _, a, z in encs[:1]:
                    for k, p, q in _elements(v, a, z):
                        if k == ENC_SCOPE:
                            t.scope = _uint(v[p:q])
                        elif k == COMPRESSION:
                            t.algo = 0
                            for c, x, y in _elements(v, p, q):
                                if c == COMP_ALGO:
                                    t.algo = _uint(v[x:y])
                                elif c == COMP_SET:
                                    t.settings = v[x:y]
        out[n] = (num, t)
    return out


@dataclass
class _Cue:
    time: int
    cluster: int
    rel: int
    dur: int | None


def _parse_cues(b: bytes, wanted: set[int]) -> dict[int, list[_Cue]]:
    out: dict[int, list[_Cue]] = defaultdict(list)
    for eid, s, e in _elements(b):
        if eid != CUE:
            continue
        time, poss = 0, []
        for k, i, j in _elements(b, s, e):
            if k == CUE_TIME:
                time = _uint(b[i:j])
            elif k == CUE_POSITIONS:
                poss.append((i, j))
        for i, j in poss:
            f = {k: _uint(b[p:q]) for k, p, q in _elements(b, i, j)}
            if f.get(CUE_TRACK) in wanted and CUE_CLUSTER in f:
                if CUE_REL not in f:
                    raise NoIndex("el índice no da la posición exacta de los subs")
                out[f[CUE_TRACK]].append(_Cue(time, f[CUE_CLUSTER], f[CUE_REL], f.get(CUE_DUR)))
    return out


def _block(b: bytes, i: int, track: int, dur: int | None) -> tuple[bytes, int | None] | int:
    """(datos, duración) del bloque que empieza en b[i], o cuántos bytes hacen falta."""
    eid, p = _vint(b, i, True)
    size, p = _vint(b, p)
    if eid not in (BLOCK_GROUP, SIMPLE_BLOCK) or size < 0:
        raise ValueError
    if p + size > len(b):
        return p + size - i
    if eid == SIMPLE_BLOCK:
        payload = b[p : p + size]
    else:
        payload = b""
        for k, x, y in _elements(b, p, p + size):
            if k == BLOCK:
                payload = b[x:y]
            elif k == BLOCK_DUR:
                dur = _uint(b[x:y])
    num, q = _vint(payload, 0)
    if num != track:
        raise ValueError
    return payload[q + 3 :], dur  # 2 de tiempo relativo + 1 de flags


def _ass_time(ms: float) -> str:
    cs = round(ms / 10)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _srt_time(ms: float) -> str:
    n = round(ms)
    return f"{n // 3600000:02d}:{n // 60000 % 60:02d}:{n // 1000 % 60:02d},{n % 1000:03d}"


def _to_ass(t: _Track, events: list[tuple[float, float, bytes]]) -> str:
    head = t.header().decode("utf-8", "replace").rstrip("\0").replace("\r\n", "\n").rstrip()
    if "[Events]" not in head:
        head += (
            "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
            "Effect, Text"
        )
    rows = []
    for start, end, raw in events:
        parts = raw.decode("utf-8", "replace").rstrip("\0\r\n").split(",", 2)
        if len(parts) < 3 or not parts[0].strip().isdigit():
            continue
        order, layer, rest = parts
        rows.append((int(order), f"Dialogue: {layer},{_ass_time(start)},{_ass_time(end)},{rest}"))
    return head + "\n" + "\n".join(x for _, x in sorted(rows)) + "\n"


def _to_srt(events: list[tuple[float, float, bytes]]) -> str:
    out = []
    for start, end, raw in sorted(events, key=lambda x: x[:2]):
        text = raw.decode("utf-8", "replace").rstrip("\0").replace("\r\n", "\n").strip()
        if text:
            out.append(f"{len(out) + 1}\n{_srt_time(start)} --> {_srt_time(end)}\n{text}\n")
    return "\n".join(out)


def _render(t: _Track, path: Path, events: list[tuple[float, float, bytes]]) -> str:
    ev = [(a, z, t.data(raw)) for a, z, raw in events]
    return _to_ass(t, ev) if path.suffix == ".ass" else _to_srt(ev)


def extract(
    url: str,
    outs: list[tuple[int, Path]],
    client: httpx.Client | None = None,
    on_part: OnPart | None = None,
) -> str:
    """Escribe cada pista (índice de ffprobe) en su fichero (.ass o .srt). Devuelve un
    resumen para el log. NoIndex si hay que recurrir a ffmpeg. `on_part` recibe lo leído hasta
    el momento ({pista: texto}, segundo hasta el que está completo)."""
    own = client is None
    client = client or httpx.Client(
        timeout=20,
        follow_redirects=True,
        limits=httpx.Limits(max_connections=WORKERS, max_keepalive_connections=WORKERS),
    )
    try:
        return _extract(_Remote(client, url), outs, on_part)
    except (IndexError, ValueError, zlib.error) as e:
        raise NoIndex(f"MKV raro: {e!r}") from e
    finally:
        if own:
            client.close()


def _extract(f: _Remote, outs: list[tuple[int, Path]], on_part: OnPart | None) -> str:
    f.head = f.get(0, HEAD)
    if len(f.head) < 64 or _vint(f.head, 0, True)[0] != EBML:
        raise NoIndex("no es un MKV")
    size, i = _vint(f.head, 4)
    eid, i = _vint(f.head, i + size, True)
    if eid != SEGMENT:
        raise NoIndex("sin segmento")
    _, base = _vint(f.head, i)

    where: dict[int, int] = {}
    for eid, s, e in _elements(f.head, base):
        if eid == SEEK_HEAD:
            for k, a, z in _elements(f.head, s, e):
                if k == SEEK:
                    d = {x: f.head[p:q] for x, p, q in _elements(f.head, a, z)}
                    if SEEK_ID in d and SEEK_POS in d:
                        where.setdefault(_uint(d[SEEK_ID]), base + _uint(d[SEEK_POS]))
        elif eid in (INFO, TRACKS, CUES):
            where[eid] = _start_of(f.head, s)
        if eid == CLUSTER:
            break

    def element(want: int) -> bytes:
        if want not in where:
            raise NoIndex(f"falta el elemento {want:X}")
        b = f.get(where[want], 64)
        eid, p = _vint(b, 0, True)
        size, p = _vint(b, p)
        if eid != want or not 0 <= size < 64 * 1024 * 1024:
            raise NoIndex(f"elemento {want:X} fuera de sitio")
        return f.get(where[want] + p, size)

    scale = 1_000_000
    for k, a, z in _elements(info := element(INFO)):
        if k == TIME_SCALE:
            scale = _uint(info[a:z])
    ms = scale / 1_000_000
    tracks = _parse_tracks(element(TRACKS))
    picked = []
    for index, path in outs:
        num, t = tracks.get(index, (0, _Track()))
        ok = {".ass": ("S_TEXT/ASS", "S_TEXT/SSA"), ".srt": ("S_TEXT/UTF8", "S_TEXT/ASCII")}
        if t.codec not in ok.get(path.suffix, ()):
            raise NoIndex(f"pista {index} {t.codec or '?'}")
        picked.append((num, t, path))
    cues = _parse_cues(element(CUES), {num for num, _, _ in picked})
    missing = [num for num, _, _ in picked if not cues.get(num)]
    if missing:
        raise NoIndex("el índice no trae los subs")

    # El tamaño de la cabecera del cluster (ID + longitud) no está en el índice: casi siempre
    # es el mismo en todo el fichero; se mira en el primero y se comprueba en cada bloque.
    first = f.get(base + cues[picked[0][0]][0].cluster, 16)
    if _vint(first, 0, True)[0] != CLUSTER:
        raise NoIndex("cluster fuera de sitio")
    hlen = _vint(first, 4)[1]

    blocks = [(base + c.cluster + c.rel, num, c) for num in cues for c in cues[num]]
    blocks.sort(key=lambda x: x[0])
    t0 = time.monotonic()
    f.get(blocks[0][0], 4096)
    latency = time.monotonic() - t0
    t0 = time.monotonic()
    got = len(f.get(blocks[0][0], PROBE))
    speed = got / max(time.monotonic() - t0 - latency, 0.02)
    join = max(64 * 1024, int(speed * latency))
    ranges: list[list] = []  # [inicio, fin, bloques]
    for pos, num, c in blocks:
        start, end = pos + 5, pos + 12 + CHUNK
        r = ranges[-1] if ranges else None
        if r and start - r[1] < join and end - r[0] < MAX_RANGE:
            ranges[-1][1] = max(ranges[-1][1], end)
            ranges[-1][2].append((pos, num, c))
        else:
            ranges.append([start, end, [(pos, num, c)]])
    for r in ranges:
        r[1] = min(r[1], f.size or r[1])

    events: dict[int, list] = defaultdict(list)

    def fetch(r: list) -> list[tuple[int, float, float, bytes]]:
        start, end, items = r
        data = f.get(start, end - start)
        got = []
        for pos, num, c in items:
            for h in dict.fromkeys((hlen, 12, *range(5, 12))):
                at = pos + h - start
                try:
                    hit = _block(data, at, num, c.dur)
                    if isinstance(hit, int):
                        hit = _block(f.get(start + at, hit), 0, num, c.dur)
                except (ValueError, IndexError, NoIndex):
                    continue
                break
            else:
                raise NoIndex("un subtítulo no está donde dice el índice")
            raw, dur = hit
            t0 = c.time * ms
            got.append((num, t0, t0 + (dur or 0) * ms, raw))
        return got

    done: list[float] = []

    def snapshot() -> None:
        """Lo que ya se puede ir traduciendo: lo leído hasta ahora, seguido desde el principio."""
        until = min(ranges[len(done)][2][0][2].time * ms / 1000, max(done))
        tracks_now = zip(outs, picked, strict=True)
        on_part({i: _render(t, p, events[n]) for (i, _), (n, t, p) in tracks_now}, until)

    with ThreadPoolExecutor(WORKERS) as pool:
        for got in pool.map(fetch, ranges):
            for num, a, z, raw in got:
                events[num].append((a, z, raw))
            done.append(max(x[1] for x in got) / 1000)
            if on_part is not None and len(done) < len(ranges):
                snapshot()
    for num, t, path in picked:
        path.write_text(_render(t, path, events[num]), encoding="utf-8", newline="")
    return (
        f"{len(blocks)} líneas en {f.requests} peticiones, "
        f"{f.read / 1e6:.1f} de {f.size / 1e6:.0f} MB, {time.monotonic() - f.started:.1f} s "
        f"(red: {speed / 1e6:.0f} MB/s, {latency * 1000:.0f} ms)"
        + (f", {f.drops} cortes" if f.drops else "")
    )


def _start_of(b: bytes, data: int) -> int:
    """Inicio del elemento cuyos datos empiezan en `data` (ID de 4 bytes + tamaño)."""
    for n in range(1, 9):
        i = data - n
        if i >= 4 and b[i] and 9 - b[i].bit_length() == n:
            try:
                if _vint(b, i - 4, True)[0] in (INFO, TRACKS, CUES):
                    return i - 4
            except (IndexError, NoIndex):
                continue
    raise NoIndex("cabecera rara")
