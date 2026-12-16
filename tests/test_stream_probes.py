import time

import httpx

from app import config, main
from app.probe_store import ProbeStatus
from app.ranking import rank
from app.sources import nyaa
from tests.test_kitsu_ranking import _item
from tests.test_main import XML, _client, assert_notice
from tests.test_realdebrid import BATCH_FILES, HASH, FakeRD
from tests.test_stream_schema import StreamResponse

HASHES = [i.infohash for i in nyaa.parse_rss(XML)]
URL = "/stream/series/kitsu:49240:5.json"


def test_rank_with_statuses() -> None:
    pairs = [
        _item("[ES] Show - 05 [1080p][Sub Español]", 1),
        _item("[MU] Show - 05 [2160p][Multi-Subs]", 1),
        _item("[MC] Show - 05 [720p][Multi-Subs]", 1),
        _item("[NC] Show - 05 [2160p][Sub Español]", 999),
        _item("[BL] Show - 05 [2160p][Sub Español]", 999),
        _item("[DE] Show - 05 [2160p][Sub Español]", 999),
    ]
    st = {p[1].infohash: s for p, s in zip(pairs, [None, None, "c", "n", "b", "d"], strict=True)}
    mapping = {
        "c": ProbeStatus.CACHED,
        "n": ProbeStatus.NOT_CACHED,
        "b": ProbeStatus.BLOCKED,
        "d": ProbeStatus.DEAD,
    }
    statuses = {h: mapping[s] for h, s in st.items() if s}
    order = [r.group for r, _ in rank(pairs, statuses)]
    # subs ES primero; dentro de multi, ⚡ 720p antes que 2160p sin sondear;
    # ⏳ al final aunque tenga subs ES; bloqueados y muertos ocultos.
    assert order == ["ES", "MC", "MU", "NC"]


def test_stream_hides_and_marks(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        monkeypatch.setattr(config, "HIDE_UNPLAYABLE", True)
        store = main.app.state.store
        store.set(HASHES[0], ProbeStatus.BLOCKED)
        store.set(HASHES[1], ProbeStatus.DEAD)
        store.set(HASHES[2], ProbeStatus.CACHED)
        store.set(HASHES[3], ProbeStatus.NOT_CACHED)
        body = c.get(URL).json()
    StreamResponse.model_validate(body)
    urls = [s["url"] for s in body["streams"]]
    assert not any(HASHES[0] in u or HASHES[1] in u for u in urls)
    by_hash = {h: s for s in body["streams"] for h in HASHES if h in s["url"]}
    assert by_hash[HASHES[2]]["name"].startswith("⚡")
    assert "En caché de RD" in by_hash[HASHES[2]]["title"]
    assert by_hash[HASHES[3]]["name"].startswith("⏳")
    assert HASHES[3] in body["streams"][-1]["url"]


def test_stream_shows_unplayable_last_with_reason(monkeypatch) -> None:
    """Por defecto (HIDE_UNPLAYABLE=false) los 🚫 salen al final, por debajo de los ⏳.
    Caso real: kitsu 50040 ep 9 solo enseñaba 1 stream porque RD bloquea el resto."""
    with _client(monkeypatch) as c:
        store = main.app.state.store
        store.set(HASHES[0], ProbeStatus.BLOCKED, "Real-Debrid 451 en /torrents/addMagnet: x")
        store.set(HASHES[1], ProbeStatus.DEAD, "No encuentro el episodio 5 dentro del torrent")
        store.set(HASHES[3], ProbeStatus.NOT_CACHED)
        body = c.get(URL).json()
    StreamResponse.model_validate(body)
    streams = body["streams"]
    assert len(streams) == len(HASHES)
    by_hash = {h: s for s in streams for h in HASHES if h in s["url"]}
    assert {HASHES[0], HASHES[1]} == {
        h for h in HASHES if h in streams[-1]["url"] + streams[-2]["url"]
    }
    assert HASHES[3] in streams[-3]["url"]  # el ⏳ justo encima
    assert by_hash[HASHES[0]]["name"].startswith("🚫")
    assert "🚫 Bloqueado por Real-Debrid (error 35)" in by_hash[HASHES[0]]["title"]
    assert "🚫 No encuentro el episodio 5 dentro del torrent" in by_hash[HASHES[1]]["title"]


def test_resolve_known_blocked_skips_rd(monkeypatch) -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        return httpx.Response(500)

    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        main.app.state.store.set(HASH, ProbeStatus.DEAD, "No encuentro el episodio 2 dentro")
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        text = assert_notice(c, r, "Torrent muerto o sin este episodio")
    assert "No encuentro el episodio 2" in text and calls == []


def test_resolve_not_cached_shows_progress(monkeypatch) -> None:
    monkeypatch.setattr("app.debrid.realdebrid.RealDebrid.resolve", _raise_not_cached)
    with _client(monkeypatch, token="tok") as c:
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert_notice(c, r, "Descargando en Real-Debrid: 40 %")
        assert main.app.state.store.get(HASH) == ProbeStatus.NOT_CACHED
        assert main._resolved.get((HASH, 2, 3)) is None  # el aviso no se cachea como enlace


async def _raise_not_cached(self, infohash, ep, season):
    from app.debrid.realdebrid import NotCached

    raise NotCached("No está en caché de Real-Debrid: downloading (47.3%).", 47.3)


def _busy_rd(downloaded: str):
    """RD simulado: la cuenta tiene `downloaded`; cualquier sondeo topa con el error 21."""
    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/rest/1.0")
        calls.append(path)
        if path == "/torrents":
            return httpx.Response(
                200, json=[{"id": "X", "hash": downloaded, "status": "downloaded"}]
            )
        return httpx.Response(503, json={"error": "too_many_active_downloads", "error_code": 21})

    return handler, calls


def _wait(cond, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.02)


def test_stream_account_cached_and_background_campaign(monkeypatch) -> None:
    handler, calls = _busy_rd(HASHES[4].upper())
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        body = c.get(URL).json()
        prober = main.app.state.prober
        _wait(lambda: prober.paused_until > 0)
        health = c.get("/health").json()
        size = prober.size
    first = body["streams"][0]
    # El torrent de la cuenta cuenta como ⚡ sin sondear y sube.
    assert HASHES[4] in first["url"]
    assert first["name"].startswith("⚡")
    # Campaña encolada; topa con el error 21 y queda pausada esperando.
    assert size == 1
    assert health["probe_campaigns"] == 1
    assert health["probes_paused_s"] > 0
    assert "/torrents/addMagnet" in calls


def test_stream_no_campaign_when_target_met(monkeypatch) -> None:
    monkeypatch.setattr(config, "PROBE_TARGET_CACHED", 2)
    handler, calls = _busy_rd(HASHES[4])
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        main.app.state.store.set(HASHES[0], ProbeStatus.CACHED)
        c.get(URL)  # cuenta (HASHES[4]) + sondeado (HASHES[0]) = 2 ⚡
        time.sleep(0.2)
        assert main.app.state.prober.size == 0
    assert "/torrents/addMagnet" not in calls


def test_stream_without_token_does_not_probe(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        c.get(URL)
        assert main.app.state.prober.size == 0


def _queries_after(seconds: float, until=lambda qs: False) -> list[str]:
    deadline = time.monotonic() + seconds
    while True:
        qs = [k[0] for k in list(nyaa._cache._data)]
        if until(qs) or time.monotonic() > deadline:
            return qs
        time.sleep(0.02)


def test_prefetch_next_episode_searches(monkeypatch) -> None:
    handler, _ = _busy_rd("f" * 40)
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        c.get(URL)
        queries = _queries_after(3, lambda qs: any("06" in q for q in qs))
    assert any("06" in q for q in queries), queries


def test_prefetch_stops_at_last_episode(monkeypatch) -> None:
    handler, _ = _busy_rd("f" * 40)
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        c.get("/stream/series/kitsu:49240:10.json")  # episodeCount = 10
        queries = _queries_after(0.5)
    assert not any("11" in q for q in queries)


def test_resolve_records_blocked(monkeypatch) -> None:
    fake = FakeRD(BATCH_FILES, errors={"/torrents/addMagnet": (451, 35)})
    with _client(monkeypatch, rd_handler=fake.handler, token="tok") as c:
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert_notice(c, r, "Real-Debrid ha bloqueado este torrent")
        assert main.app.state.store.get(HASH) == ProbeStatus.BLOCKED


def test_resolve_records_dead(monkeypatch) -> None:
    fake = FakeRD(BATCH_FILES, status="magnet_error")
    with _client(monkeypatch, rd_handler=fake.handler, token="tok") as c:
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert_notice(c, r, "Torrent muerto o sin este episodio")
        assert main.app.state.store.get(HASH) == ProbeStatus.DEAD


def test_resolve_success_records_cached(monkeypatch) -> None:
    fake = FakeRD(BATCH_FILES)
    with _client(monkeypatch, rd_handler=fake.handler, token="tok") as c:
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "https://real-debrid.com/dl/2"
        assert main.app.state.store.get(HASH) == ProbeStatus.CACHED


def test_resolve_marks_user_busy_and_releases(monkeypatch) -> None:
    seen = []
    fake = FakeRD(BATCH_FILES)

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(main.app.state.prober.user_busy)
        return fake.handler(req)

    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert main.app.state.prober.user_busy == 0
    assert seen and all(b == 1 for b in seen)


def test_resolve_records_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("app.debrid.realdebrid.UNAVAILABLE_RETRY", 0)
    fake = FakeRD(BATCH_FILES, errors={"/unrestrict/link": (503, 19)})
    with _client(monkeypatch, rd_handler=fake.handler, token="tok") as c:
        r = c.get(f"/resolve/{HASH}?ep=2&s=3", follow_redirects=False)
        assert_notice(c, r, "Real-Debrid no puede servirlo ahora")
        assert main.app.state.store.get(HASH) == ProbeStatus.UNAVAILABLE


def test_unavailable_loses_lightning_even_if_in_account(monkeypatch) -> None:
    handler, _ = _busy_rd(HASHES[0])  # descargado en la cuenta...
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        main.app.state.store.set(HASHES[0], ProbeStatus.UNAVAILABLE)  # ...pero falla con 19
        body = c.get(URL).json()
    s = next(s for s in body["streams"] if HASHES[0] in s["url"])
    assert s["name"].startswith("⚠️")
    assert "error 19" in s["title"]
    assert HASHES[0] in body["streams"][-1]["url"]  # al fondo, con los ⏳


def test_rank_unavailable_at_bottom() -> None:
    pairs = [_item("[A] Show - 05 [1080p][Sub Español]", 1), _item("[B] Show - 05 [480p]", 1)]
    statuses = {pairs[0][1].infohash: ProbeStatus.UNAVAILABLE}
    assert [r.group for r, _ in rank(pairs, statuses)] == ["B", "A"]


def test_opening_another_episode_cancels_old_campaign(monkeypatch) -> None:
    handler, _ = _busy_rd("f" * 40)  # error 21 → la campaña queda pausada y activa
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        prober = main.app.state.prober
        c.get(URL)  # ep 5
        _wait(lambda: "49240:5" in prober.active)
        c.get("/stream/series/kitsu:49240:3.json")  # el usuario salta al ep 3
        _wait(lambda: "49240:5" not in prober.active)
        active, focus = set(prober.active), set(prober.focus)
    assert "49240:5" not in active
    assert focus == {"49240:2", "49240:3", "49240:4"}


def test_next_episode_request_keeps_current_campaign(monkeypatch) -> None:
    """Stremio pide /stream del ep N+1 al abrir el reproductor del N: no debe cancelarlo."""
    handler, _ = _busy_rd("f" * 40)
    with _client(monkeypatch, rd_handler=handler, token="tok") as c:
        prober = main.app.state.prober
        c.get(URL)  # ep 5
        _wait(lambda: "49240:5" in prober.active)
        c.get("/stream/series/kitsu:49240:6.json")
        active, current = set(prober.active), prober.current
    assert "49240:5" in active and current == "49240:6"
