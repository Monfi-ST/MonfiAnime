"""RD + TorBox en /stream y /resolve, y degradación a solo RD."""

import httpx

from app import main
from app.debrid.ratelimit import RateLimiter
from app.debrid.torbox import TorBox
from app.probe_store import ProbeStatus
from tests.test_main import _client, assert_notice
from tests.test_realdebrid import BATCH_FILES, HASH, FakeRD
from tests.test_stream_probes import HASHES, URL
from tests.test_stream_schema import StreamResponse
from tests.test_torbox import ITEM, FakeTB

TB_URL = "https://store-000.example.tb-cdn.st/dl/TOKEN"
_AsyncClient = httpx.AsyncClient  # test_main lo sustituye durante sus clientes


class CachedTB(FakeTB):
    """TorBox con `cached` en caché (checkcached) y resolve del fixture real."""

    def __init__(self, cached: set[str], status: int = 200) -> None:
        super().__init__(status=status)
        self.cached = cached

    def handler(self, req: httpx.Request) -> httpx.Response:
        if self.status == 200 and req.url.path.endswith("/torrents/checkcached"):
            asked = req.url.params["hash"].split(",")
            data = {
                h: {"hash": h, "files": ITEM["data"]["files"]} for h in asked if h in self.cached
            }
            return httpx.Response(200, json={"success": True, "data": data})
        return super().handler(req)


def _use_tb(fake: FakeTB) -> TorBox:
    client = _AsyncClient(transport=httpx.MockTransport(fake.handler))
    tb = TorBox("key", client, poll_timeout=0.2, poll_interval=0.05, limiter=RateLimiter(10**6))
    main.app.state.tb = tb
    return tb


def test_stream_blocked_in_rd_but_cached_in_torbox_is_lightning_tb(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        store = main.app.state.store
        store.set(HASHES[0], ProbeStatus.BLOCKED)  # RD lo bloquea, TorBox lo tiene
        store.set(HASHES[1], ProbeStatus.BLOCKED)  # bloqueado en los dos
        store.set(HASHES[2], ProbeStatus.CACHED)  # ⚡ en RD (manda RD)
        _use_tb(CachedTB({HASHES[0], HASHES[2]}))
        body = c.get(URL).json()
        health = c.get("/health").json()
    StreamResponse.model_validate(body)
    by_hash = {h: s for s in body["streams"] for h in HASHES if h in s["url"]}
    assert by_hash[HASHES[0]]["name"].startswith("⚡TB ")
    assert "En caché de TorBox" in by_hash[HASHES[0]]["title"]
    assert by_hash[HASHES[1]]["name"].startswith("🚫")
    assert by_hash[HASHES[2]]["name"].startswith("⚡ ")
    assert health["torbox"] is True


def test_resolve_falls_back_to_torbox_when_rd_blocks(monkeypatch) -> None:
    rd = FakeRD(BATCH_FILES, errors={"/torrents/addMagnet": (451, 35)})
    seen = []
    monkeypatch.setattr(main, "_prepare_subs", lambda *a: seen.append(a))
    with _client(monkeypatch, rd_handler=rd.handler, token="tok") as c:
        main.app.state.subs.os.api_key = "key"
        _use_tb(CachedTB(set()))  # aunque TorBox no lo tenga en caché: RD nunca podrá
        r = c.get(f"/resolve/{HASH}?ep=9&s=1&k=kitsu:50040:9", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == TB_URL
        assert main.app.state.store.get(HASH) == ProbeStatus.BLOCKED  # el resultado de RD
    assert seen and seen[0][-1] == "[Judas] Yanisuu - S01E09.mkv"  # nombre para los subs


def test_resolve_known_blocked_and_cached_in_torbox_skips_rd(monkeypatch) -> None:
    calls = []

    def rd_handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        return httpx.Response(500)

    with _client(monkeypatch, rd_handler=rd_handler, token="tok") as c:
        main.app.state.store.set(HASH, ProbeStatus.BLOCKED)
        _use_tb(CachedTB({HASH}))
        r = c.get(f"/resolve/{HASH}?ep=9&s=1", follow_redirects=False)
    assert r.headers["location"] == TB_URL and calls == []


def test_rd_not_cached_and_not_in_torbox_does_not_add_to_torbox(monkeypatch) -> None:
    rd = FakeRD(BATCH_FILES, status="downloading")
    monkeypatch.setattr(main.config, "RD_TOKEN", "tok")
    with _client(monkeypatch, rd_handler=rd.handler, token="tok") as c:
        main.app.state.rd.poll_timeout = 0.1
        fake = CachedTB(set())
        _use_tb(fake)
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert_notice(c, r, "Descargando en Real-Debrid")
    assert "/v1/api/torrents/createtorrent" not in [f"/v1/api{p}" for p in fake.calls]


def test_torbox_rejected_degrades_to_rd_only(monkeypatch, caplog) -> None:
    rd = FakeRD(BATCH_FILES, errors={"/torrents/addMagnet": (451, 35)})
    with _client(monkeypatch, rd_handler=rd.handler, token="tok") as c:
        main.app.state.store.set(HASHES[0], ProbeStatus.BLOCKED)
        tb = _use_tb(CachedTB({HASHES[0]}, status=401))
        body = c.get(URL).json()  # sin errores: TorBox se desactiva y sigue con RD
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert_notice(c, r, "Real-Debrid ha bloqueado este torrent")
        health = c.get("/health").json()
    StreamResponse.model_validate(body)
    assert not tb.active and health["torbox"] is False
    assert not any(s["name"].startswith("⚡TB") for s in body["streams"])
    assert caplog.text.count("TorBox desactivado") == 1
