import asyncio
import json
import lzma
from pathlib import Path

import httpx
import pytest

from app import config
from app.debrid.ratelimit import RateLimiter
from app.meta.kitsu import AnimeMeta
from app.subs import animetosho, tools
from app.subs.manager import SubsManager, filename_from_url, rank_subs
from app.subs.opensubtitles import OpenSubtitles, SubCandidate

_AsyncClient = httpx.AsyncClient  # test_main lo sustituye en sus tests
FIX = Path(__file__).parent / "fixtures"
FEATURES = json.loads((FIX / "os_features_chuunibyou.json").read_text("utf-8"))
SUBS_REN = json.loads((FIX / "os_subtitles_ren_es.json").read_text("utf-8"))
TOSHO = json.loads((FIX / "animetosho_judas_chuunibyou.json").read_text("utf-8"))
JUDAS = "d882d6f8ac68c173fb86a6fc65249f0a7c749f47"
URL_S2E11 = "https://x.download.real-debrid.com/d/ABC/%5BJudas%5D%20Chuunibyou%20S2%20-%2011.mkv"
REF_ASS = "[Script Info]\n\n[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hi\n"
ES_SRT = "1\n00:00:03,100 --> 00:00:04,810\nShichimiya.\n"
META = AnimeMeta(
    "13672",
    ("Chuunibyou demo Koi ga Shitai! Ren", "Love, Chunibyo & Other Delusions"),
    2,
    12,
    "TV",
)


class FakeAPIs:
    """OpenSubtitles + AnimeTosho simulados con respuestas reales."""

    def __init__(self, tosho: dict | None = None) -> None:
        self.tosho = TOSHO if tosho is None else tosho
        self.calls: list[str] = []
        self.downloads = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append(f"{req.method} {req.url.host}{path}")
        if req.url.host == "api.opensubtitles.com":
            assert req.headers["Api-Key"] == "key"
            if path.endswith("/features"):
                return httpx.Response(200, json=FEATURES)
            if path.endswith("/subtitles"):
                assert req.url.params["languages"] == "es"
                return httpx.Response(200, json=SUBS_REN)
            if path.endswith("/login"):
                return httpx.Response(
                    200,
                    json={
                        "token": "jwt",
                        "base_url": "api.opensubtitles.com",
                        "user": {"allowed_downloads": 20},
                    },
                )
            if path.endswith("/download"):
                assert req.headers["Authorization"] == "Bearer jwt"
                self.downloads += 1
                return httpx.Response(
                    200,
                    json={
                        "link": "https://dl.opensubtitles.org/file.srt",
                        "remaining": 19,
                        "reset_time_utc": "2026-10-06T23:59:59.999Z",
                    },
                )
        if req.url.host == "dl.opensubtitles.org":
            return httpx.Response(200, content=ES_SRT.encode("cp1252"))
        if req.url.host == "feed.animetosho.org":
            return httpx.Response(200, json=self.tosho)
        if req.url.host == "storage.animetosho.org":
            assert path == f"/attach/{870825:08x}/file.xz"  # la pista "Full", no la de carteles
            return httpx.Response(200, content=lzma.compress(REF_ASS.encode()))
        return httpx.Response(404)


def _os(fake: FakeAPIs, client: httpx.AsyncClient) -> OpenSubtitles:
    return OpenSubtitles(client, "key", "user", "pass", limiter=RateLimiter(10**6))


def _client(fake: FakeAPIs) -> httpx.AsyncClient:
    return _AsyncClient(transport=httpx.MockTransport(fake.handler))


# --- OpenSubtitles -------------------------------------------------------------


async def test_os_search_finds_show_and_filters_episode() -> None:
    fake = FakeAPIs()
    async with _client(fake) as c:
        osc = _os(fake, c)
        assert await osc.find_show(("Love, Chunibyo & Other Delusions",), False) == 13672
        cands = await osc.search(META.titles, 11, 2, False)
        assert [x.release for x in cands] == [
            "[HorribleSubs] Chuunibyou demo Koi ga Shitai. Ren - S02E11 [720p]"
        ]
        assert cands[0].ai and (cands[0].season, cands[0].episode) == (2, 11)
        assert await osc.search(META.titles, 3, 2, False) == []  # otro episodio


async def test_os_download_logs_in_and_tracks_quota() -> None:
    fake = FakeAPIs()
    async with _client(fake) as c:
        osc = _os(fake, c)
        data = await osc.download("123")
    assert data.decode("cp1252") == ES_SRT
    assert osc.remaining == 19 and osc.token == "jwt"


# --- ranking y utilidades -------------------------------------------------------


def test_rank_subs_prefers_same_release_and_human() -> None:
    cands = [
        SubCandidate("os", "1", "[SubsPlease] Show - 05 (1080p)", downloads=900),
        SubCandidate("os", "2", "[Judas] Show - 05 [1080p]", downloads=10, ai=True),
        SubCandidate("os", "3", "[Judas] Show - 05 [1080p]", downloads=5),
        SubCandidate("os", "4", "[Judas] Show - 06 [1080p]", downloads=9999),
        SubCandidate("os", "5", "cualquiera", hash_match=True),
    ]
    ranked = rank_subs(cands, "[Judas] Show - 05 [1080p][x265].mkv", 5)
    assert [c.id for c in ranked] == ["5", "3", "2", "1", "4"]
    other_season = [SubCandidate("os", "6", "x", season=1), SubCandidate("os", "7", "y", season=2)]
    assert [c.id for c in rank_subs(other_season, "v.mkv", 5, 2)] == ["7", "6"]


def test_filename_from_rd_url() -> None:
    assert filename_from_url(URL_S2E11) == "[Judas] Chuunibyou S2 - 11.mkv"


def test_pick_reference_prefers_full_english_text_track() -> None:
    streams = [
        {"index": 0, "codec_type": "video", "codec_name": "hevc"},
        {"index": 1, "codec_type": "audio", "codec_name": "opus", "tags": {"language": "eng"}},
        {"index": 2, "codec_type": "audio", "codec_name": "opus", "tags": {"language": "jpn"}},
        {"index": 3, "codec_type": "subtitle", "codec_name": "ass",
         "tags": {"language": "eng", "title": "English(MK) Songs / Signs"}},
        {"index": 4, "codec_type": "subtitle", "codec_name": "ass",
         "tags": {"language": "eng", "title": "English[MK] Full"}},
        {"index": 5, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle",
         "tags": {"language": "eng", "title": "English[PGS] Full"}},
    ]  # fmt: skip
    assert tools.pick_reference(streams) == (4, ".ass")
    assert tools.pick_audio(streams) == 2
    assert tools.pick_reference(streams[:3] + streams[5:]) is None  # PGS no sirve


def test_to_srt_normalizes_encoding(tmp_path) -> None:
    out = tmp_path / "x.srt"
    tools.to_srt("1\r\n00:00:01,000 --> 00:00:02,000\r\n¡Qué!\r\n".encode("cp1252"), out)
    assert out.read_text("utf-8") == "1\n00:00:01,000 --> 00:00:02,000\n¡Qué!\n"


async def test_animetosho_picks_full_track() -> None:
    fake = FakeAPIs()
    async with _client(fake) as c:
        data, ext = await animetosho.english_track(c, JUDAS, "[Judas] Chuunibyou S2 - 11.mkv")
        assert ext == ".ass" and data.decode() == REF_ASS
        assert await animetosho.english_track(c, JUDAS, "otro.mkv") is None


# --- gestor ---------------------------------------------------------------------


@pytest.fixture
def fake_alass(monkeypatch) -> list:
    calls = []

    def alass(ref: Path, inc: Path, out: Path) -> str:
        calls.append((ref.name, inc.read_text("utf-8")))
        out.write_text("SYNC\n" + inc.read_text("utf-8"), encoding="utf-8", newline="")
        return "shifted block of 1 subtitles by 0:00:01"

    monkeypatch.setattr(tools, "alass", alass)
    return calls


async def test_manager_syncs_against_animetosho_reference(tmp_path, fake_alass) -> None:
    fake = FakeAPIs()
    async with _client(fake) as c:
        subs = SubsManager(c, _os(fake, c), tmp_path)
        job = subs.prepare("kitsu:13672:11", META, JUDAS, 11, 2, URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
        assert job.best is not None
        assert job.sync_path(job.best).read_text("utf-8") == "SYNC\n" + ES_SRT
        assert fake_alass == [("ref.ass", ES_SRT)]
        assert subs.job_for("kitsu:13672:11", None) is job
        assert subs.job_for("kitsu:otro", "[Judas] Chuunibyou S2 - 11.mkv") is job
        # Segunda vez: todo sale del disco (ni descarga ni alass).
        subs2 = SubsManager(c, _os(fake, c), tmp_path)
        job2 = subs2.prepare("kitsu:13672:11", META, JUDAS, 11, 2, URL_S2E11)
        await asyncio.wait_for(job2.done.wait(), 5)
    assert fake.downloads == 1 and len(fake_alass) == 1


async def test_manager_falls_back_to_ffmpeg_audio(tmp_path, fake_alass, monkeypatch) -> None:
    fake = FakeAPIs(tosho={})
    streams = [{"index": 1, "codec_type": "audio", "codec_name": "aac", "tags": {}}]
    monkeypatch.setattr(tools, "probe_streams", lambda url: streams)
    monkeypatch.setattr(tools, "extract", lambda url, i, out: out.write_bytes(b"audio"))
    async with _client(fake) as c:
        subs = SubsManager(c, _os(fake, c), tmp_path)
        job = subs.prepare("kitsu:13672:11", META, JUDAS, 11, 2, URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
    assert fake_alass[0][0] == "ref.mka"
    assert job.sync_path(job.best).exists()
    assert not (job.dir / "ref.mka").exists()  # el audio no se guarda


async def test_manager_without_candidates(tmp_path, fake_alass, monkeypatch) -> None:
    fake = FakeAPIs()
    async with _client(fake) as c:
        subs = SubsManager(c, _os(fake, c), tmp_path)
        job = subs.prepare("kitsu:13672:3", META, JUDAS, 3, 2, URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
    assert job.candidates == [] and job.best is None and not fake_alass


# --- endpoints ------------------------------------------------------------------


def _app_with_subs(monkeypatch, tmp_path, fake: FakeAPIs):
    from app import config
    from tests.test_main import _client as main_client

    monkeypatch.setattr(config, "SUBS_SYNC_WAIT", 0.3)
    tc = main_client(monkeypatch)
    tc.__enter__()
    c = _client(fake)
    tc.app.state.subs = SubsManager(c, _os(fake, c), tmp_path)
    return tc


def test_subtitles_endpoint_lists_sync_and_original(monkeypatch, tmp_path, fake_alass) -> None:
    from app import config

    tc = _app_with_subs(monkeypatch, tmp_path, FakeAPIs())
    try:
        subs = tc.app.state.subs
        job = tc.portal.call(lambda: _prepare(subs, "kitsu:13672:11"))
        extra = "filename=%5BJudas%5D%20Chuunibyou%20S2%20-%2011.mkv&videoSize=231990892"
        r = tc.get(f"/subtitles/series/kitsu:13672:11/{extra}.json")
        body = r.json()["subtitles"]
        assert [s["label"] for s in body] == ["ES sincronizado", "ES original"]
        assert all(s["lang"] == "spa" and s["id"] for s in body)
        assert body[0]["url"] == f"{config.BASE_URL}/subfile/{job.key}/sync.srt"
        assert tc.get(f"/subfile/{job.key}/sync.srt").text == "SYNC\n" + ES_SRT
        orig = tc.get(body[1]["url"].removeprefix(config.BASE_URL))
        assert orig.text == ES_SRT and "subrip" in orig.headers["content-type"]
        # Sin trabajo para ese vídeo: lista vacía.
        assert tc.get("/subtitles/series/kitsu:1:1.json").json() == {"subtitles": []}
        assert tc.get("/subfile/nada/sync.srt").status_code == 404
    finally:
        tc.__exit__(None, None, None)


def test_sync_file_falls_back_to_original_when_not_ready(monkeypatch, tmp_path) -> None:
    import threading

    gate = threading.Event()

    def slow_alass(ref, inc, out):
        gate.wait(5)
        out.write_text("SYNC", encoding="utf-8")
        return ""

    monkeypatch.setattr(tools, "alass", slow_alass)
    tc = _app_with_subs(monkeypatch, tmp_path, FakeAPIs())
    try:
        job = tc.portal.call(lambda: _prepare(tc.app.state.subs, "kitsu:13672:11", wait=False))
        tc.portal.call(lambda: _wait_searched(job))
        r = tc.get(f"/subfile/{job.key}/sync.srt")  # SUBS_SYNC_WAIT = 0,3 s
        assert r.status_code == 200 and r.text == ES_SRT
    finally:
        gate.set()
        tc.__exit__(None, None, None)


async def _prepare(subs: SubsManager, sid: str, wait: bool = True):
    job = subs.prepare(sid, META, JUDAS, 11, 2, URL_S2E11)
    if wait:
        await asyncio.wait_for(job.done.wait(), 5)
    return job


async def _wait_searched(job) -> None:
    async def loop() -> None:
        while job.best is None:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(loop(), 5)


def test_resolve_passes_stremio_id_to_subs(monkeypatch) -> None:
    from app import main
    from tests.test_main import _client as main_client

    seen = []
    monkeypatch.setattr(main.config, "OPENSUBTITLES_API_KEY", "key")

    def fake_prepare(app_, sid, infohash, ep, s, url, filename=None):
        seen.append((sid, infohash, ep, s, url))

    monkeypatch.setattr(main, "_prepare_subs", fake_prepare)
    with main_client(monkeypatch, token="tok") as tc:
        tc.app.state.subs.os.api_key = "key"
        main._resolved.set((JUDAS, 11, 2), URL_S2E11)
        r = tc.get(f"/resolve/{JUDAS}?ep=11&s=2&k=kitsu:13672:11", follow_redirects=False)
    assert r.status_code == 302
    assert seen == [("kitsu:13672:11", JUDAS, 11, 2, URL_S2E11)]


def test_subtitles_response_matches_stremio_core(monkeypatch, tmp_path, fake_alass) -> None:
    """stremio-core `Subtitles`: id, lang, url obligatorios; label y fonts opcionales."""
    from pydantic import AnyHttpUrl, BaseModel, ConfigDict, StrictStr

    class CoreSubtitle(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        id: StrictStr
        lang: StrictStr
        url: AnyHttpUrl
        label: StrictStr | None = None

    class Response(BaseModel):
        subtitles: list[CoreSubtitle]
        cacheMaxAge: int | None = None

    tc = _app_with_subs(monkeypatch, tmp_path, FakeAPIs())
    try:
        tc.portal.call(lambda: _prepare(tc.app.state.subs, "kitsu:13672:11"))
        body = Response.model_validate(tc.get("/subtitles/series/kitsu:13672:11.json").json())
        assert len({s.id for s in body.subtitles}) == len(body.subtitles) == 2
    finally:
        tc.__exit__(None, None, None)


def test_title_variants() -> None:
    from app.subs.opensubtitles import title_variants

    assert title_variants("Love, Chunibyo & Other Delusions!: Heart Throb") == [
        "Love, Chunibyo & Other Delusions!: Heart Throb",
        "Love, Chunibyo & Other Delusions!",
        "Love, Chunibyo & Other",
        "Love, Chunibyo &",
        "Love, Chunibyo",
    ]


ASS_HEAD = "[Script Info]\n\n[Events]\nFormat: Layer, Start, End, Style, Name, Text\n"


@pytest.mark.skipif(not Path(config.ALASS_PATH).exists(), reason="alass no instalado")
def test_real_alass_fixes_offset(tmp_path) -> None:
    def ts(x: float, sep: str) -> str:
        return f"{int(x // 3600)}:{int(x % 3600 // 60):02d}:{x % 60:06.3f}".replace(".", sep)

    starts = [5 + i * 7.3 + (i % 3) for i in range(60)]
    ref = ASS_HEAD + "".join(
        f"Dialogue: 0,{ts(t, '.')[:-1]},{ts(t + 2, '.')[:-1]},Default,,0,0,0,,l{i}\n"
        for i, t in enumerate(starts)
    )
    inc = "".join(
        f"{i + 1}\n0{ts(t + 3, ',')} --> 0{ts(t + 5, ',')}\nl{i}\n\n" for i, t in enumerate(starts)
    )
    (tmp_path / "ref.ass").write_text(ref, encoding="utf-8")
    (tmp_path / "es.srt").write_text(inc, encoding="utf-8")
    summary = tools.alass(tmp_path / "ref.ass", tmp_path / "es.srt", tmp_path / "out.srt")
    assert "shifted block" in summary
    assert "00:00:05,000 -->" in (tmp_path / "out.srt").read_text("utf-8")


SIGNS_ASS = """[Script Info]
[Events]
Dialogue: 0,0:00:01.00,0:00:02.00,TS,,0,0,0,,{\\pos(10,20)}Ginkgo
Dialogue: 0,0:00:01.00,0:00:02.00,ed kara,,0,0,0,,{\\k20}ka{\\k30}ra
"""
FULL_ASS = """[Script Info]
[Events]
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hello there.
Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,{\\i1}How are you?{\\i0}
Dialogue: 0,0:00:05.00,0:00:06.00,TS,,0,0,0,,{\\pos(10,20)}Sign
""" + "".join(f"Dialogue: 0,0:01:00.00,0:01:01.00,Default,,0,0,0,,Line {n}\n" for n in range(100))


def test_dialogue_score_ignores_signs_and_karaoke() -> None:
    assert tools.dialogue_score(SIGNS_ASS.encode()) == 0
    assert tools.dialogue_score(FULL_ASS.encode()) == 102
    assert tools.dialogue_score(ES_SRT.encode()) >= 1


async def test_manager_picks_english_track_with_dialogue(tmp_path, monkeypatch) -> None:
    # Caso real [YURI] Chuunibyou BD: dos pistas inglesas sin "Signs" en el nombre; la 1ª
    # solo trae carteles y karaoke. Se sacan las dos en una lectura y gana la de diálogo.
    streams = [
        {"index": 3, "codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "eng"}},
        {"index": 4, "codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "eng"}},
    ]
    calls = []

    def extract_many(url, outs, on_part=None):
        calls.append([i for i, _ in outs])
        for i, out in outs:
            out.write_text(SIGNS_ASS if i == 3 else FULL_ASS, "utf-8")

    monkeypatch.setattr(tools, "probe_streams", lambda url: streams)
    monkeypatch.setattr(tools, "extract_many", extract_many)
    fake = FakeAPIs(tosho={})
    async with _client(fake) as c:
        subs = SubsManager(c, _os(fake, c), tmp_path)
        job = subs.prepare("kitsu:1:9", META, JUDAS, 9, 1, URL_S2E11)
        ref = await subs._reference(job, audio=False)
    assert calls == [[3, 4]] and ref.read_text("utf-8") == FULL_ASS
    assert sorted(p.name for p in job.dir.iterdir()) == ["ref.ass"]


async def test_manager_marks_signs_only_release(tmp_path, monkeypatch) -> None:
    # Caso real [YURI] Chuunibyou BD (pack): sus 3 pistas inglesas son de carteles y canciones.
    streams = [
        {"index": i, "codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "eng"}}
        for i in (3, 5, 7)
    ]
    calls = []

    def extract_many(url, outs, on_part=None):
        calls.append(len(outs))
        for _, out in outs:
            out.write_text(SIGNS_ASS, "utf-8")

    monkeypatch.setattr(tools, "probe_streams", lambda url: streams)
    monkeypatch.setattr(tools, "extract_many", extract_many)
    fake = FakeAPIs(tosho={})
    async with _client(fake) as c:
        subs = SubsManager(c, _os(fake, c), tmp_path)
        job = subs.prepare("kitsu:1:6", META, JUDAS, 6, 1, URL_S2E11)
        assert await subs._reference(job, audio=False) is None
        assert job.infohash in subs.signs_only
        assert await subs._reference(job, audio=False) is None  # no se vuelve a descargar
        assert calls == [3]
        assert job.infohash in SubsManager(c, _os(fake, c), tmp_path).signs_only  # en disco
