"""Vídeo que ya trae subs ES (caso real: Judas Super no Ura S01E09 por TorBox, con
"Spanish[ESP]" y "Spanish[LAT]"): no se traduce y se ofrece "ES incluido en el vídeo"."""

import asyncio
import copy
import lzma

import httpx
import pytest

from app import config
from app.subs import animetosho, tools
from app.subs.manager import SubsManager
from app.subs.translate.service import TranslationService
from tests import test_subs as ts
from tests.test_translate import Fake, FakeTranslator

ES_EMBEDDED = "1\n00:00:01,000 --> 00:00:02,000\n¿Shichimiya?\n"
# ffprobe real del enlace de TorBox del Judas S01E09 (resumido).
STREAMS = [
    {"index": 0, "codec_type": "video", "codec_name": "hevc", "tags": {"language": "jpn"}},
    {"index": 1, "codec_type": "audio", "codec_name": "aac", "tags": {"language": "jpn"}},
    {"index": 2, "codec_type": "subtitle", "codec_name": "ass",
     "tags": {"language": "eng", "title": "English"}},
    {"index": 6, "codec_type": "subtitle", "codec_name": "subrip",
     "tags": {"language": "spa", "title": "Spanish[ESP]"}},
    {"index": 7, "codec_type": "subtitle", "codec_name": "ass",
     "tags": {"language": "spa", "title": "Spanish[LAT]"}},
]  # fmt: skip


def test_pick_spanish_prefers_text_tracks() -> None:
    assert tools.pick_spanish(STREAMS) == (6, ".srt")
    pgs = [{"index": 3, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle",
            "tags": {"language": "und", "title": "Español (PGS)"}}]  # fmt: skip
    assert tools.pick_spanish(pgs) == (3, None)
    assert tools.pick_spanish(STREAMS[:3]) is None


def test_animetosho_spanish_track() -> None:
    tracks = [
        {"id": 1, "type": "subtitle", "info": {"codec": "PGS", "lang": "spa"}},
        {"id": 2, "type": "subtitle", "info": {"codec": "ASS", "lang": "spa", "name": "Latino"}},
        {"id": 3, "type": "subtitle", "info": {"codec": "ASS", "lang": "eng"}},
    ]
    assert animetosho.spanish_track(tracks) == (2, ".ass")
    assert animetosho.spanish_track(tracks[2:]) is None


@pytest.fixture
def ffprobe_with_es(monkeypatch) -> list:
    extracted = []
    monkeypatch.setattr(tools, "probe_streams", lambda url: STREAMS)

    def extract(url, index, out):
        extracted.append(index)
        out.write_text(ES_EMBEDDED, encoding="utf-8")

    monkeypatch.setattr(tools, "extract", extract)
    return extracted


class NoTosho(Fake):
    """OpenSubtitles sin subs ES y AnimeTosho sin el torrent (lo normal desde mayo de 2026)."""

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.host == "feed.animetosho.org":
            return httpx.Response(404, json={"error": "Requested torrent not found"})
        return super().handler(req)


async def test_ffprobe_es_track_skips_translation(tmp_path, ffprobe_with_es) -> None:
    fake, tr = NoTosho("none"), FakeTranslator()
    async with ts._client(fake) as c:
        subs = SubsManager(c, ts._os(fake, c), tmp_path, TranslationService(tr))
        job = subs.prepare("kitsu:50040:9", ts.META, ts.JUDAS, 9, 1, ts.URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
    assert tr.calls == [] and job.translated is None  # sin gastar crédito
    assert ffprobe_with_es == [6]
    assert job.embedded.read_text("utf-8") == ES_EMBEDDED
    assert subs.offers_embedded(job) and not subs.offers_translation(job)


async def test_animetosho_es_track_without_ffmpeg(tmp_path, monkeypatch) -> None:
    tosho = copy.deepcopy(ts.TOSHO)
    for f in tosho["files"]:
        if f["filename"].endswith("S2 - 11.mkv"):
            f["attachments"].append(
                {"id": 999, "type": "subtitle", "info": {"codec": "SRT", "lang": "spa"}}
            )

    class WithEs(Fake):
        def handler(self, req: httpx.Request) -> httpx.Response:
            if req.url.host == "feed.animetosho.org":
                return httpx.Response(200, json=tosho)
            if req.url.path == f"/attach/{999:08x}/file.xz":
                return httpx.Response(200, content=lzma.compress(ES_EMBEDDED.encode()))
            return super().handler(req)

    monkeypatch.setattr(tools, "probe_streams", lambda url: pytest.fail("no hace falta ffprobe"))
    fake, tr = WithEs("none"), FakeTranslator()
    async with ts._client(fake) as c:
        subs = SubsManager(c, ts._os(fake, c), tmp_path, TranslationService(tr))
        job = subs.prepare("kitsu:13672:11", ts.META, ts.JUDAS, 11, 2, ts.URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
    assert job.embedded_es == ("animetosho", 999, ".srt") and tr.calls == []
    assert job.embedded.read_text("utf-8") == ES_EMBEDDED


def test_subtitles_lists_embedded_first(monkeypatch, tmp_path, ffprobe_with_es) -> None:
    fake = NoTosho("ai")  # solo un sub de IA en OpenSubtitles
    tc = ts._app_with_subs(monkeypatch, tmp_path, fake)
    try:
        c = ts._client(fake)
        tc.app.state.subs = SubsManager(
            c, ts._os(fake, c), tmp_path, TranslationService(FakeTranslator())
        )
        tc.portal.call(lambda: ts._prepare(tc.app.state.subs, "kitsu:13672:11"))
        body = tc.get("/subtitles/series/kitsu:13672:11.json").json()["subtitles"]
        labels = [s["label"] for s in body]
        assert labels[0] == "ES incluido en el vídeo" and "ES (traducido de EN)" not in labels
        r = tc.get(body[0]["url"].removeprefix(config.BASE_URL))
        assert r.status_code == 200 and r.text == ES_EMBEDDED
    finally:
        tc.__exit__(None, None, None)


async def test_embedded_ass_is_flattened_without_tags(tmp_path, monkeypatch) -> None:
    ass = (
        "[Script Info]\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:02.73,Sign,,0,0,0,,{\\an8\\c&H403526&}¡Bebe, bebé!\n"
    )
    streams = [{"index": 7, "codec_type": "subtitle", "codec_name": "ass",
                "tags": {"language": "spa", "title": "Spanish[LAT]"}}]  # fmt: skip
    monkeypatch.setattr(tools, "probe_streams", lambda url: streams)
    monkeypatch.setattr(tools, "extract", lambda url, i, out: out.write_text(ass, encoding="utf-8"))
    fake = NoTosho("none")
    async with ts._client(fake) as c:
        subs = SubsManager(c, ts._os(fake, c), tmp_path)
        job = subs.prepare("kitsu:50040:9", ts.META, ts.JUDAS, 9, 1, ts.URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
    assert job.embedded.read_text("utf-8") == "1\n00:00:00,000 --> 00:00:02,730\n¡Bebe, bebé!\n\n"
