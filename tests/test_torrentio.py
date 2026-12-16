"""Torrentio: títulos reales de su API (Fool Night ep 1, kitsu:50792:1, dic 2026)."""

import httpx
import pytest

from app import config, main
from app.parsing.release import parse_release
from app.sources import torrentio

STREAMS = [
    {"title": "[VARYG] Fool Night S01 1080p NF WEB-DL MULTi DDP5.1 H (Multi-Subs)\n"
              "Fool.Night.S01E01.Red.Spider.Lily.1080p.NF.WEB-DL.MULTi.DDP5.1.H.264-VARYG.mkv\n"
              "👤 110 💾 2.63 GB ⚙️ nekoBT\nDubbed / Multi Audio / Multi Subs / 🇬🇧 / 🇷🇺",
     "infoHash": "8b3db81461dc2e599191b36413daae874f4ec042", "fileIdx": 0},
    {"title": "Fool Night S01E01 1080p WEB H264-SUGOI\n👤 39 💾 1.1 GB ⚙️ EZTV\n🇬🇧 / 🇷🇺",
     "infoHash": "770c4efeed8844674efb855ca9f27a8b83eb604e", "fileIdx": 0},
    {"title": "Fool Night S01 1080p NF WEB.DL MULTi DDP5.1 H.264-VARYG (Multi-Audio Multi-Subs "
              "Batch) {imdb-tt43613803}\n"
              "Fool.Night.S01E01.Red.Spider.Lily.1080p.NF.WEB.DL.MULTi.DDP5.1.H.264-VARYG.mkv\n"
              "👤 4 💾 2.63 GB ⚙️ EXT\nDubbed / Multi Audio / Multi Subs",
     "infoHash": "3be218658aab27965958471c2ce9cb7b2e51016b", "fileIdx": 0},
    {"title": "Fool Night [HDTV 1080p][Cap.101]\n👤 4 💾 501.38 MB ⚙️ EXT",
     "infoHash": "32930aa00f6341a01c483331397aca276e479ff4", "fileIdx": 0},
    {"title": "Fool Night (2026) WEB-DL 1080p\nFool Night - 01 [1080p][Rus].mkv\n"
              "👤 4 💾 1004.17 MB ⚙️ TorrentGalaxy\n🇷🇺",
     "infoHash": "c18f165a4dceb64600fc12b0d331a0a706ac132e", "fileIdx": 10},
    {"title": "sin hash", "infoHash": ""},
]  # fmt: skip


def test_to_item_reads_name_seeders_size_and_tracker() -> None:
    it = torrentio.to_item(STREAMS[0])
    assert it.title.startswith("[VARYG] Fool Night S01 1080p NF WEB-DL")
    assert (it.seeders, it.size, it.category, it.source) == (
        110,
        int(2.63 * 2**30),
        "nekoBT",
        "torrentio",
    )
    assert torrentio.to_item(STREAMS[3]).size == int(501.38 * 2**20)
    assert torrentio.to_item(STREAMS[-1]) is None


def test_real_titles_parse() -> None:
    # El de los trackers en español y los "scene" que no están en Nyaa.
    assert parse_release("Fool Night [HDTV 1080p][Cap.101]").episodes == ((1, 1),)
    sugoi = parse_release("Fool Night S01E01 1080p WEB H264-SUGOI")
    assert sugoi.episodes == ((1, 1),) and sugoi.group == "SUGOI"
    assert parse_release("[GM] Fool Night S01E01-E12").episodes == ((1, 12),)
    assert parse_release(
        "Fool.Night.1x01.Lirio.arana.(Spanish.Japanese.Subs).WEB-DL.1080p.x265-EAC3"
    ).episodes == ((1, 1),)
    ru = "Ночь дурака / Fool Night [01x01-04 из 12] (2026) WEBRip-HEVC 1080p by VLDeshka"
    assert parse_release(ru).episodes == ((1, 4),)
    assert parse_release("Video 1920x1080 S01E05").episodes == ((5, 5),)


def test_vouched_trusts_torrentio_only_when_we_cannot_read_the_episode() -> None:
    it = torrentio.to_item(STREAMS[4])  # "Fool Night (2026) WEB-DL 1080p": sin episodio
    rel = parse_release(it.title)
    assert main._vouched(it, rel, 1, 1)
    other = torrentio.to_item({**STREAMS[1], "title": "Fool Night S01E05 1080p WEB H264-SUGOI"})
    assert not main._vouched(other, parse_release(other.title), 1, 1)  # dice que es el 5
    nyaa_item = torrentio.to_item(STREAMS[4]).__class__(**{**it.__dict__, "source": "nyaa"})
    assert not main._vouched(nyaa_item, rel, 1, 1)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setattr(config, "TORRENTIO", True)
    torrentio._cache._data.clear()
    torrentio.paused_until = 0.0


async def test_search_uses_kitsu_id_and_caches(on) -> None:
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, json={"streams": STREAMS})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        items = await torrentio.search(c, "50792", 1)
        again = await torrentio.search(c, "50792", 1)
        movie = await torrentio.search(c, "123", None)
    assert seen[0].endswith("/stream/series/kitsu:50792:1.json") and len(items) == 5
    assert again == items and seen[1].endswith("/stream/movie/kitsu:123.json") and movie


async def test_search_pauses_on_429_and_survives_errors(on) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429))) as c:
        assert await torrentio.search(c, "1", 1) == []
        assert torrentio.paused_until > 0
    torrentio.paused_until = 0.0
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as c:
        assert await torrentio.search(c, "1", 2) == []
