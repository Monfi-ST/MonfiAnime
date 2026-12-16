import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app import config, notice
from app.debrid.realdebrid import Blocked, Dead, NotCached, RDError, Unavailable
from app.probe_store import ProbeStatus


def test_messages_per_error() -> None:
    assert notice.for_error(NotCached("x", 47.3)).title == "Descargando en Real-Debrid: 40 %"
    assert notice.for_error(NotCached("x", 99.9)).title.endswith(": 90 %")  # nunca "100 %"
    assert notice.for_error(NotCached("x")).title.endswith(": 0 %")
    assert notice.for_error(Blocked("x")).title == "Real-Debrid ha bloqueado este torrent"
    dead = notice.for_error(Dead("No encuentro el episodio 11 dentro del torrent"))
    assert dead.detail == "No encuentro el episodio 11 dentro del torrent"
    assert notice.for_error(Unavailable("x")).title == "Real-Debrid no puede servirlo ahora"
    other = notice.for_error(RDError("Real-Debrid no responde: ReadTimeout"))
    assert other.title == "Error de Real-Debrid" and "ReadTimeout" in other.detail
    assert notice.for_status(ProbeStatus.BLOCKED) == notice.for_error(Blocked("y"))


def test_cache_key_by_message_and_rounded_progress() -> None:
    assert notice.downloading(41).key == notice.downloading(49.9).key
    assert notice.downloading(41).key != notice.downloading(51).key
    assert notice.for_status(ProbeStatus.BLOCKED).key != notice.downloading(0).key


async def test_video_generated_once(monkeypatch, tmp_path) -> None:
    calls = []
    monkeypatch.setattr(config, "NOTICE_DIR", tmp_path)
    monkeypatch.setattr(notice, "render", lambda n, out: (calls.append(n), out.write_bytes(b"v")))
    a = await notice.video_for(notice.downloading(42))
    b = await notice.video_for(notice.downloading(48))
    assert a == b == tmp_path / f"{notice.downloading(40).key}.mp4" and len(calls) == 1


async def test_video_none_when_ffmpeg_fails(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(config, "NOTICE_DIR", tmp_path)
    monkeypatch.setattr(config, "FFMPEG_PATH", str(tmp_path / "no-existe.exe"))
    assert await notice.video_for(notice.downloading(10)) is None


@pytest.mark.skipif(not shutil.which(config.FFMPEG_PATH), reason="ffmpeg no instalado")
def test_real_ffmpeg_render(tmp_path) -> None:
    out = tmp_path / "x.mp4"
    n = notice.for_status(ProbeStatus.DEAD, "No encuentro el episodio 11 dentro del torrent")
    notice.render(n, out)
    probe = subprocess.run(
        [config.FFPROBE_PATH, "-v", "error", "-show_entries", "format=duration:stream=codec_name",
         "-of", "json", str(out)],
        capture_output=True, check=True,
    )  # fmt: skip
    info = json.loads(probe.stdout)
    assert abs(float(info["format"]["duration"]) - notice.DURATION) < 0.5
    assert {s["codec_name"] for s in info["streams"]} == {"h264", "aac"}
    assert out.stat().st_size < 300_000 and not list(Path(tmp_path).glob("tmp-*"))
