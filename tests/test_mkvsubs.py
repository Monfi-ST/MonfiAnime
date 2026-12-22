"""Extraer subs de un MKV remoto por su índice (sin descargar el vídeo)."""

import re
import shutil
import subprocess

import httpx
import pytest

from app.subs import mkvsubs

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="sin ffmpeg")
ASS = """[Script Info]
ScriptType: v4.00+

[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Arial,20

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _mkv(tmp_path, extra=()) -> bytes:
    """Un MKV real de 2 min con vídeo pesado y dos pistas inglesas (ASS y SRT)."""
    ass, srt, out = tmp_path / "a.ass", tmp_path / "b.srt", tmp_path / "v.mkv"
    rows, cues = [], []
    for n in range(40):
        t = n * 3
        rows.append(f"Dialogue: 0,0:{t // 60:02d}:{t % 60:02d}.50,0:{t // 60:02d}:{t % 60 + 1:02d}"
                    f".90,Default,,0,0,0,,{{\\i1}}Line {n}, with commas")  # fmt: skip
        cues.append(f"{n + 1}\n00:{t // 60:02d}:{t % 60:02d},250 --> 00:{t // 60:02d}:"
                    f"{t % 60 + 1:02d},750\nSub {n}\nsecond row {'x' * (9000 if n == 7 else 1)}\n")  # fmt: skip
    ass.write_text(ASS + "\n".join(rows) + "\n")
    srt.write_text("\n".join(cues))
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "nullsrc=s=320x180:r=10:d=120,geq=random(1)*255:128:128", "-i", ass, "-i", srt,
         "-map", "0", "-map", "1", "-map", "2", "-c:v", "mpeg2video", "-b:v", "6M", "-g", "20",
         "-c:s:0", "ass", "-c:s:1", "srt", *extra, out], check=True)  # fmt: skip
    return out.read_bytes()


def _serve(data: bytes, ranges: bool = True):  # noqa: ANN202
    def handler(req: httpx.Request) -> httpx.Response:
        m = re.match(r"bytes=(\d+)-(\d+)", req.headers.get("range", ""))
        if not ranges or not m:
            return httpx.Response(200, content=b"todo")
        a, b = int(m[1]), min(int(m[2]), len(data) - 1)
        return httpx.Response(206, content=data[a : b + 1],
                              headers={"content-range": f"bytes {a}-{b}/{len(data)}"})  # fmt: skip

    return httpx.Client(transport=httpx.MockTransport(handler))


@needs_ffmpeg
def test_extracts_by_index_same_as_ffmpeg(tmp_path, monkeypatch) -> None:
    data = _mkv(tmp_path)
    monkeypatch.setattr(mkvsubs, "HEAD", 4096)
    a, s = tmp_path / "o.ass", tmp_path / "o.srt"
    monkeypatch.setattr(mkvsubs, "PROBE", 4096)
    monkeypatch.setattr(mkvsubs, "MAX_RANGE", 5_000_000)
    parts = []
    summary = mkvsubs.extract("http://x/v.mkv", [(1, a), (2, s)], _serve(data),
                              on_part=lambda t, u: parts.append((t, u)))  # fmt: skip
    text, until = parts[len(parts) // 2]
    assert 30 < until < 100 and "Line 0," in text[1] and "Line 39" not in text[1]
    assert [u for _, u in parts] == sorted(u for _, u in parts)
    for index, path in ((1, a), (2, s)):
        ref = tmp_path / f"ref{path.suffix}"
        codec = ["-c", "copy"] if path.suffix == ".ass" else ["-c:s", "srt"]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", tmp_path / "v.mkv", "-map",
                        f"0:{index}", *codec, ref], check=True)  # fmt: skip
        want = [x for x in ref.read_text().split("\n") if x.strip()]
        got = [x for x in path.read_text().split("\n") if x.strip()]
        if path.suffix == ".ass":
            want = [x for x in want if x.startswith("Dialogue")]
            got = [x for x in got if x.startswith("Dialogue")]
        assert got == want, summary
    assert "[V4+ Styles]" in a.read_text()


@needs_ffmpeg
def test_falls_back_when_not_possible(tmp_path) -> None:
    data = _mkv(tmp_path)
    out = [(1, tmp_path / "o.ass")]
    with pytest.raises(mkvsubs.NoIndex):
        mkvsubs.extract("http://x", out, _serve(data, ranges=False))
    with pytest.raises(mkvsubs.NoIndex):
        mkvsubs.extract("http://x", out, _serve(b"\0\0\0\x20ftypisom" + bytes(500)))
    with pytest.raises(mkvsubs.NoIndex):  # el vídeo no es una pista de texto
        mkvsubs.extract("http://x", [(0, tmp_path / "o.ass")], _serve(data))
    with pytest.raises(mkvsubs.NoIndex):  # cortado: sin índice
        mkvsubs.extract("http://x", out, _serve(data[: len(data) // 2]))
