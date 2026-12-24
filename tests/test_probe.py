import asyncio
import time

import httpx
import pytest

from app.debrid import probe as probe_mod
from app.debrid.probe import Prober, probe
from app.debrid.ratelimit import RateLimiter
from app.debrid.realdebrid import RDBusy, RDError, RealDebrid
from app.probe_store import TTL, ProbeStatus, ProbeStore
from tests.test_realdebrid import BATCH_FILES, HASH, FakeRD


@pytest.fixture(autouse=True)
def fast_probe(monkeypatch) -> None:
    monkeypatch.setattr(probe_mod, "PROBE_TIMEOUT", 0.05)


def _rd(fake: FakeRD) -> RealDebrid:
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return RealDebrid(
        "tok",
        client,
        poll_interval=0.01,
        limiter=RateLimiter(10**6),
        add_limiter=RateLimiter(10**6),
    )


# --- almacén -----------------------------------------------------------------


def test_store_ttl_by_status() -> None:
    now = [1000.0]
    store = ProbeStore(":memory:", clock=lambda: now[0])
    store.set("A" * 40, ProbeStatus.NOT_CACHED)
    store.set("b" * 40, ProbeStatus.DEAD)
    assert store.get("a" * 40) == ProbeStatus.NOT_CACHED
    now[0] += TTL[ProbeStatus.NOT_CACHED] + 1
    assert store.get("a" * 40) is None
    assert store.get_many(["a" * 40, "b" * 40]) == {"b" * 40: ProbeStatus.DEAD}
    assert store.purge_expired() == 0  # caducado, pero sigue como historial
    store.remember([("a" * 40, "1", "[G] Show - 01", "G", "WEB-DL")])
    assert store.history() == [("a" * 40, "1", "G", "WEB-DL", ProbeStatus.NOT_CACHED)]
    now[0] += 181 * 24 * 3600
    assert store.purge_expired() == 2
    assert store.history() == []


def test_old_30_day_blocks_are_shortened(tmp_path) -> None:
    now = [1000.0]
    path = tmp_path / "p.sqlite"
    old = ProbeStore(path, clock=lambda: now[0])
    old.set("b" * 40, ProbeStatus.BLOCKED)
    old.db.execute("UPDATE probes SET expires_at = checked_at + ?", (30 * 24 * 3600,))
    old.db.close()
    now[0] += 7 * 3600
    assert ProbeStore(path, clock=lambda: now[0]).get("b" * 40) is None


def test_store_ttls() -> None:
    assert TTL[ProbeStatus.NOT_CACHED] == 6 * 3600
    assert TTL[ProbeStatus.CACHED] == 24 * 3600
    assert TTL[ProbeStatus.BLOCKED] == 6 * 3600  # RD rechaza y al rato acepta
    assert TTL[ProbeStatus.DEAD] >= 30 * 24 * 3600


def test_store_persists_on_disk(tmp_path) -> None:
    path = tmp_path / "data" / "probes.sqlite"
    ProbeStore(path).set(HASH, ProbeStatus.CACHED)
    assert ProbeStore(path).get(HASH) == ProbeStatus.CACHED


# --- sondeo ------------------------------------------------------------------


async def test_probe_cached_unrestricts_and_deletes() -> None:
    fake = FakeRD(BATCH_FILES)
    assert (await probe(_rd(fake), HASH, 2, 3))[0] == ProbeStatus.CACHED
    assert "POST /unrestrict/link" in fake.calls
    assert fake.calls[-1] == "DELETE /torrents/delete/NEW"


async def test_probe_not_cached_is_deleted() -> None:
    fake = FakeRD(BATCH_FILES, cached=False)
    assert (await probe(_rd(fake), HASH, 2, 3))[0] == ProbeStatus.NOT_CACHED
    assert "DELETE /torrents/delete/NEW" in fake.calls


@pytest.mark.parametrize("where", ["/torrents/addMagnet", "/unrestrict/link"])
async def test_probe_blocked(where: str) -> None:
    fake = FakeRD(BATCH_FILES, errors={where: (451, 35)})
    assert (await probe(_rd(fake), HASH, 2, 3))[0] == ProbeStatus.BLOCKED
    if where == "/torrents/addMagnet":
        assert not any(c.startswith("DELETE") for c in fake.calls)
    else:
        assert "DELETE /torrents/delete/NEW" in fake.calls


@pytest.mark.parametrize("status", ["magnet_error", "dead", "error"])
async def test_probe_dead(status: str) -> None:
    fake = FakeRD(BATCH_FILES, status=status)
    assert (await probe(_rd(fake), HASH, 2, 3))[0] == ProbeStatus.DEAD
    assert "DELETE /torrents/delete/NEW" in fake.calls


async def test_probe_without_episode_is_dead() -> None:
    assert (await probe(_rd(FakeRD(BATCH_FILES)), HASH, 9, 3))[0] == ProbeStatus.DEAD


async def test_probe_does_not_delete_account_torrents() -> None:
    files = [dict(f, selected=1) for f in BATCH_FILES[:3]]
    info = {"id": "OLD", "status": "downloaded", "files": files, "links": ["L1", "L2", "L3"]}
    fake = FakeRD(
        BATCH_FILES, existing=[{"id": "OLD", "hash": HASH, "status": "downloaded", "info": info}]
    )
    assert (await probe(_rd(fake), HASH, 2, 3))[0] == ProbeStatus.CACHED
    assert not any(c.startswith(("DELETE", "POST /torrents/addMagnet")) for c in fake.calls)


async def test_probe_keeps_users_downloading_torrent() -> None:
    fake = FakeRD(
        BATCH_FILES,
        existing=[{"id": "MINE", "hash": HASH, "status": "downloading"}],
        status="downloading",
    )
    assert (await probe(_rd(fake), HASH, 2, 3))[0] == ProbeStatus.NOT_CACHED
    assert not any(c.startswith("DELETE") for c in fake.calls)


# --- campañas adaptativas ----------------------------------------------------

C, N, B, D = (
    ProbeStatus.CACHED,
    ProbeStatus.NOT_CACHED,
    ProbeStatus.BLOCKED,
    ProbeStatus.DEAD,
)


def h(i: int) -> str:
    return f"{i:040x}"


def scripted(monkeypatch, results: dict[str, list]) -> list[str]:
    """Sustituye `probe` por uno que devuelve (o lanza) lo indicado por hash, en orden."""
    calls: list[str] = []

    async def fake_probe(rd, infohash, ep, season, inspect=None):
        calls.append(infohash)
        r = results[infohash].pop(0)
        if isinstance(r, Exception):
            raise r
        return r, ""

    monkeypatch.setattr(probe_mod, "probe", fake_probe)
    return calls


def _prober(target: int = 5, max_probes: int = 40) -> Prober:
    return Prober(None, ProbeStore(":memory:"), target_cached=target, max_probes=max_probes)


async def _run(prober: Prober) -> None:
    prober.start()
    await asyncio.wait_for(prober.join(), 2)
    await prober.stop()


async def test_campaign_stops_at_target_cached(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(i): [s] for i, s in enumerate([B, C, D, N, C, C, C])})
    prober = _prober(target=2)
    assert prober.enqueue_campaign("k", [h(i) for i in range(7)], {}, 5, 1)
    await _run(prober)
    # En orden de ranking; BLOCKED/DEAD/NOT_CACHED no cuentan; para al 2.º ⚡.
    assert calls == [h(0), h(1), h(2), h(3), h(4)]
    assert prober.store.get(h(4)) == C
    assert prober.store.get(h(5)) is None
    assert prober.size == 0


async def test_campaign_stops_at_max(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(i): [B] for i in range(10)})
    prober = _prober(target=5, max_probes=4)
    prober.enqueue_campaign("k", [h(i) for i in range(10)], {}, 5, 1)
    await _run(prober)
    assert calls == [h(0), h(1), h(2), h(3)]


async def test_campaign_counts_known_cached_and_skips_known(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(i): [C] for i in range(10)})
    prober = _prober(target=3)
    known = {h(0): C, h(1): B, h(2): C}  # 2 ⚡ ya conocidos (p.ej. de la cuenta)
    prober.enqueue_campaign("k", [h(i) for i in range(10)], known, 5, 1)
    await _run(prober)
    assert calls == [h(3)]


async def test_campaign_not_needed() -> None:
    prober = _prober(target=2)
    ranked = [h(0), h(1), h(2)]
    assert not prober.enqueue_campaign("a", ranked, {h(0): C, h(1): C}, 5, 1)  # objetivo cumplido
    assert not prober.enqueue_campaign(
        "b", ranked, {x: B for x in ranked}, 5, 1
    )  # nada que sondear
    assert prober.enqueue_campaign("c", ranked, {}, 5, 1)
    assert not prober.enqueue_campaign("c", ranked, {}, 5, 1)  # misma campaña ya activa
    assert prober.size == 1


async def test_campaign_probes_es_even_if_target_met(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(i): [C] for i in range(6)})
    prober = _prober(target=2)
    known = {h(0): C, h(1): C}  # objetivo ya cubierto (p.ej. por la cuenta)
    must = frozenset({h(4)})
    assert prober.enqueue_campaign("k", [h(i) for i in range(6)], known, 5, 1, must=must)
    await _run(prober)
    assert calls == [h(4)]
    assert not prober.enqueue_campaign("k2", [h(0), h(1), h(2)], known, 5, 1, must=must)


async def test_campaign_keeps_probing_es_after_reaching_target(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(i): [C] for i in range(6)})
    prober = _prober(target=1)
    prober.enqueue_campaign("k", [h(i) for i in range(6)], {}, 5, 1, must=frozenset({h(3)}))
    await _run(prober)
    assert calls == [h(0), h(3)]


async def test_campaign_skips_hash_probed_meanwhile(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(1): [C]})
    prober = _prober(target=2)
    prober.enqueue_campaign("k", [h(0), h(1)], {}, 5, 1)
    prober.store.set(h(0), C)  # lo sondeó otra campaña antes de llegar
    await _run(prober)
    assert calls == [h(1)]


async def test_campaign_pauses_on_busy_and_retries_same(monkeypatch) -> None:
    busy = RDBusy("busy", 21)
    busy.retry_after = 0.05
    calls = scripted(monkeypatch, {h(0): [busy, C], h(1): [C]})
    prober = _prober(target=2)
    prober.enqueue_campaign("k", [h(0), h(1)], {}, 5, 1)
    await _run(prober)
    assert calls == [h(0), h(0), h(1)]
    assert prober.paused_until > 0


async def test_campaign_survives_unexpected_rd_error(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(0): [RDError("x")], h(1): [C]})
    prober = _prober(target=1)
    prober.enqueue_campaign("k", [h(0), h(1)], {}, 5, 1)
    await _run(prober)
    assert calls == [h(0), h(1)]
    assert prober.store.get(h(0)) is None


async def test_campaign_with_real_rd_probe_stores_result() -> None:
    store = ProbeStore(":memory:")
    prober = Prober(_rd(FakeRD(BATCH_FILES)), store)
    prober.enqueue_campaign("k", [HASH], {}, 2, 3)
    await _run(prober)
    assert store.get(HASH) == C


async def test_campaign_waits_while_user_resolves(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(0): [C]})
    prober = _prober(target=1)
    prober.user_busy = 1
    prober.enqueue_campaign("k", [h(0)], {}, 5, 1)
    prober.start()
    await asyncio.sleep(0.3)
    assert calls == []  # esperando al /resolve del usuario
    prober.user_busy = 0
    await asyncio.wait_for(prober.join(), 2)
    await prober.stop()
    assert calls == [h(0)]


async def test_probe_19_persistent_is_unavailable(monkeypatch) -> None:
    monkeypatch.setattr("app.debrid.realdebrid.UNAVAILABLE_RETRY", 0)
    fake = FakeRD(BATCH_FILES, errors={"/unrestrict/link": (503, 19)})
    status, detail = await probe(_rd(fake), HASH, 2, 3)
    assert status == ProbeStatus.UNAVAILABLE
    assert "19" in detail
    assert not [t for t in fake.torrents if t["id"] == "NEW"]  # nada se queda en la cuenta


def test_unavailable_ttl() -> None:
    assert TTL[ProbeStatus.UNAVAILABLE] == 6 * 3600


# --- prioridad y foco ----------------------------------------------------------


async def test_current_campaign_runs_before_prefetch(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(1): [B], h(2): [B]})
    prober = _prober()
    prober.enqueue_campaign("anime:9", [h(2)], {}, 9, 1, Prober.PRIORITY_PREFETCH)
    prober.enqueue_campaign("anime:8", [h(1)], {}, 8, 1, Prober.PRIORITY_CURRENT)
    await _run(prober)
    assert calls == [h(1), h(2)]


async def test_focus_cancels_queued_and_rejects_late_enqueue(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(1): [B], h(5): [B]})
    prober = _prober()
    prober.enqueue_campaign("viejo:8", [h(1)], {}, 8, 1)
    prober.set_focus({"nuevo:1", "nuevo:2"})
    assert not prober.enqueue_campaign("viejo:9", [h(2)], {}, 9, 1)  # prefetch tardío
    assert prober.enqueue_campaign("nuevo:1", [h(5)], {}, 1, 1)
    await _run(prober)
    assert calls == [h(5)]
    assert prober.size == 0


async def test_focus_cancels_running_campaign(monkeypatch) -> None:
    prober = _prober(target=5)
    calls: list[str] = []

    async def fake_probe(rd, infohash, ep, season, inspect=None):
        calls.append(infohash)
        if len(calls) == 2:
            prober.set_focus({"otro:1"})  # el usuario abre otro episodio
        return B, ""

    monkeypatch.setattr(probe_mod, "probe", fake_probe)
    prober.enqueue_campaign("viejo:8", [h(i) for i in range(10)], {}, 8, 1)
    await _run(prober)
    assert calls == [h(0), h(1)]


async def test_cancel_while_paused_by_rd(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(0): [B]})
    prober = _prober()
    prober.paused_until = time.monotonic() + 600  # RD nos tiene pausados 10 min
    prober.enqueue_campaign("viejo:8", [h(0)], {}, 8, 1)
    prober.start()
    await asyncio.sleep(0.1)
    prober.set_focus({"nuevo:1"})
    await asyncio.wait_for(prober.join(), 3)  # sale sin esperar la pausa
    await prober.stop()
    assert calls == []


async def test_running_prefetch_yields_to_current_episode(monkeypatch) -> None:
    """Caso real (kitsu 50040): el prefetch del ep 10 (40 sondeos, ~4 min) tapaba al ep 9."""
    prober = _prober(target=5)
    calls: list[str] = []

    async def fake_probe(rd, infohash, ep, season, inspect=None):
        calls.append(infohash)
        if infohash == h(11):  # mientras sondea el prefetch, el usuario vuelve al ep 9
            prober.set_focus({"a:9", "a:10"}, current="a:9")
            prober.enqueue_campaign("a:9", [h(1), h(2)], {}, 9, 1)
        return B, ""

    monkeypatch.setattr(probe_mod, "probe", fake_probe)
    prober.set_focus({"a:9", "a:10"}, current="a:10")
    prober.enqueue_campaign(
        "a:10", [h(10), h(11), h(12), h(13)], {}, 10, 1, Prober.PRIORITY_PREFETCH
    )
    await _run(prober)
    assert calls == [h(10), h(11), h(1), h(2), h(12), h(13)]  # el 10 sigue después


async def test_current_wins_over_older_campaign_of_same_priority(monkeypatch) -> None:
    calls = scripted(monkeypatch, {h(i): [B] for i in range(4)})
    prober = _prober()
    prober.set_focus({"a:9", "a:10"}, current="a:10")
    prober.enqueue_campaign("a:9", [h(0), h(1)], {}, 9, 1)
    prober.enqueue_campaign("a:10", [h(2), h(3)], {}, 10, 1)
    await _run(prober)
    assert calls == [h(2), h(3), h(0), h(1)]


async def test_prefetch_promoted_when_it_becomes_current(monkeypatch) -> None:
    """Prefetch del N+1 ya encolado y Stremio pide su /stream: pasa delante sin bucles."""
    calls = scripted(monkeypatch, {h(i): [B] for i in range(4)})
    prober = _prober()
    prober.enqueue_campaign("a:10", [h(2), h(3)], {}, 10, 1, Prober.PRIORITY_PREFETCH)
    prober.enqueue_campaign("a:9", [h(0), h(1)], {}, 9, 1)
    prober.set_focus({"a:8", "a:9", "a:10", "a:11"}, current="a:10")
    assert not prober.enqueue_campaign("a:10", [h(2), h(3)], {}, 10, 1)  # ya estaba
    await _run(prober)
    assert calls == [h(2), h(3), h(0), h(1)]
