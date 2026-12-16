"""Pistas reales del vídeo (ffprobe de la cabecera) → 🇪🇸✓ en el ranking; TorBox borra lo que
añade solo para mirar; prefetch de subs del ep N+1 del mismo release."""

import asyncio
from dataclasses import replace

import httpx
import pytest

from app import main
from app.debrid import probe as probe_mod
from app.debrid.ratelimit import RateLimiter
from app.debrid.torbox import TorBox
from app.parsing.release import SubsEs, parse_release
from app.probe_store import ProbeStatus, ProbeStore
from app.ranking import rank
from app.subs import tools
from tests.test_embedded_es import STREAMS
from tests.test_kitsu_ranking import _item
from tests.test_realdebrid import BATCH_FILES, HASH, FakeRD, _rd
from tests.test_torbox import ITEM, FakeTB

_AsyncClient = httpx.AsyncClient


def test_store_tracks() -> None:
    store = ProbeStore(":memory:")
    store.set_tracks("A" * 40, True, ["eng", "spa"])
    store.set_tracks("b" * 40, False, ["eng"])
    assert store.tracks(["a" * 40, "b" * 40, "c" * 40]) == {"a" * 40: True, "b" * 40: False}


def test_verified_tracks_override_title() -> None:
    store = ProbeStore(":memory:")
    pairs = [
        _item("[Multi] Show - 05 [1080p][Multi-Subs]", 1),  # dice multi, no trae ES → baja
        _item("[Plain] Show - 05 [720p]", 1),  # no dice nada, trae ES → 🇪🇸✓
        _item("[Esp] Show - 05 [1080p][Sub Español]", 999),  # hardsub: se queda como está
    ]
    store.set_tracks(pairs[0][1].infohash, False)
    store.set_tracks(pairs[1][1].infohash, True)
    store.set_tracks(pairs[2][1].infohash, False)
    out, no_es = main.apply_verified_tracks(store, pairs)
    assert [r.subs_es for r, _ in out] == [SubsEs.NONE, SubsEs.VERIFIED, SubsEs.EXPLICIT]
    assert no_es == {pairs[0][1].infohash}
    assert [r.group for r, _ in rank(out)] == ["Plain", "Esp", "Multi"]  # verificado primero
    s = main.to_stream(*out[1], 5, 1)
    assert s["name"].startswith("🇪🇸✓") and "verificado" in s["title"]
    assert "Sin subs ES (verificado)" in main.to_stream(*out[0], 5, 1, verified_no_es=True)["title"]


async def test_probe_inspects_link_before_deleting() -> None:
    seen = []

    async def inspect(infohash, link):
        seen.append((infohash, link, [t["id"] for t in fake.torrents]))
        raise RuntimeError("ffprobe roto")  # no cambia el resultado del sondeo

    fake = FakeRD(BATCH_FILES)
    status, _ = await probe_mod.probe(_rd(fake), HASH, 2, 3, inspect)
    assert status == ProbeStatus.CACHED
    assert seen and seen[0][1] == "https://real-debrid.com/dl/2" and seen[0][2]  # aún en RD
    assert not [t for t in fake.torrents if t["id"] == "NEW"]  # y luego se borra


class AccountTB(FakeTB):
    def __init__(self, mine: list[str]) -> None:
        super().__init__()
        self.hashes = mine
        self.deleted: list[int] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/v1/api")
        if path == "/torrents/mylist" and "id" not in req.url.params:
            data = [{"id": 1, "hash": h} for h in self.hashes]
            return httpx.Response(200, json={"success": True, "data": data})
        if path == "/torrents/controltorrent":
            self.deleted.append(int(req.read().decode().split('"torrent_id":')[1].split(",")[0]))
            return httpx.Response(200, json={"success": True, "data": None})
        if path == "/torrents/checkcached":
            asked = req.url.params["hash"].split(",")
            data = {h: {"hash": h, "files": ITEM["data"]["files"]} for h in asked}
            return httpx.Response(200, json={"success": True, "data": data})
        return super().handler(req)


def _tb(fake: FakeTB) -> TorBox:
    client = _AsyncClient(transport=httpx.MockTransport(fake.handler))
    return TorBox("key", client, poll_timeout=0.2, poll_interval=0.05, limiter=RateLimiter(10**6))


async def test_torbox_inspect_deletes_only_what_it_added() -> None:
    urls = []

    async def fn(url):
        urls.append(url)

    added = AccountTB(mine=[])
    await _tb(added).inspect("a" * 40, 9, 1, fn)
    assert urls and added.deleted == [ITEM["data"]["id"]]
    mine = AccountTB(mine=["a" * 40])  # ya estaba en tu cuenta: no se toca
    await _tb(mine).inspect("a" * 40, 9, 1, fn)
    assert mine.deleted == []
    playing = AccountTB(mine=[])
    tb = _tb(playing)
    await tb.resolve("a" * 40, 9, 1)  # lo estás reproduciendo
    await tb.inspect("a" * 40, 9, 1, fn)
    assert playing.deleted == []


async def test_verify_tb_tracks_top_8_unknown(monkeypatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(tools, "probe_streams", lambda url: STREAMS)
    store = ProbeStore(":memory:")
    hashes = [f"{i:040x}" for i in range(12)]
    store.set_tracks(hashes[0], False)  # ya conocido: no se repite
    fake = AccountTB(mine=[])
    app_ = SimpleNamespace(
        state=SimpleNamespace(store=store, tb=_tb(fake), prober=SimpleNamespace(user_busy=0))
    )
    meta = SimpleNamespace(season=1)
    await main.verify_tb_tracks(app_, meta, 9, hashes)
    known = store.tracks(hashes)
    assert known[hashes[0]] is False
    assert [h for h in hashes[1:] if known.get(h)] == hashes[1:9]  # 8 nuevos, con ES
    assert len(fake.deleted) == 8


def test_next_release_same_group_and_resolution() -> None:
    cur = parse_release("[Judas] Show - S01E09 [1080p][HEVC][Multi-Subs]")
    pairs = [
        _item("[Erai-raws] Show - 10 [1080p]", 99),
        _item("[Judas] Show - S01E10 [720p][HEVC]", 50),
        _item("[Judas] Show - S01E10 [1080p][HEVC][Multi-Subs]", 10),
    ]
    st = {it.infohash: ProbeStatus.CACHED for _, it in pairs}
    assert main.next_release(cur, "x" * 40, pairs, st) == pairs[2][1].infohash
    st[pairs[2][1].infohash] = ProbeStatus.BLOCKED  # sin ⚡ no se pone nada a descargar
    assert main.next_release(cur, "x" * 40, pairs, st) is None
    pack = parse_release("[Judas] Show (01-12) [1080p][Batch]")
    st = {"p" * 40: ProbeStatus.CACHED}
    batch = [(pack, pairs[0][1].__class__(**{**pairs[0][1].__dict__, "infohash": "p" * 40}))]
    assert main.next_release(pack, "p" * 40, batch, st) == "p" * 40  # mismo pack


async def test_prefetch_subs_prepares_next_episode(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.meta.kitsu import AnimeMeta

    meta = AnimeMeta("50040", ("Show",), 1, 12, "TV")
    cur = "[Judas] Show - S01E09 [1080p][HEVC][Multi-Subs]"
    rel, item = _item("[Judas] Show - S01E10 [1080p][HEVC][Multi-Subs]", 10)
    nxt_pair = (rel, replace(item, infohash="d" * 40))
    store = ProbeStore(":memory:")
    store.remember([("c" * 40, "50040", cur, "Judas", None)])
    store.set(nxt_pair[1].infohash, ProbeStatus.CACHED)
    prepared = []

    async def get_meta(client, kid):
        return meta

    async def find(client, m, ep, budget=None):
        assert ep == 10
        return [nxt_pair]

    async def resolve_any(app_, h, ep, s):
        return "https://cdn/next.mkv"

    async def account(rd):
        return set()

    monkeypatch.setattr(main.kitsu, "get_meta", get_meta)
    monkeypatch.setattr(main, "find_candidates", find)
    monkeypatch.setattr(main, "_resolve_any", resolve_any)
    monkeypatch.setattr(main, "_account_cached", account)
    main._resolved._data.clear()
    main._subs_prefetched.clear()
    subs = SimpleNamespace(prepare=lambda *a: prepared.append(a))
    app_ = SimpleNamespace(
        state=SimpleNamespace(
            http=None, store=store, rd=None, tb=SimpleNamespace(active=False), subs=subs
        )
    )
    job = SimpleNamespace(done=asyncio.Event())
    task = asyncio.create_task(main.prefetch_subs(app_, "kitsu:50040:9", "c" * 40, 9, 1, job))
    await asyncio.sleep(0.05)
    assert prepared == []  # espera a que acaben los subs del ep que estás viendo
    job.done.set()
    await asyncio.wait_for(task, 2)
    assert prepared[0][0] == "kitsu:50040:10" and prepared[0][2] == nxt_pair[1].infohash
    assert main._resolved.get((nxt_pair[1].infohash, 10, 1)) == "https://cdn/next.mkv"


@pytest.fixture(autouse=True)
def _clean():
    yield
    main._subs_prefetched.clear()
