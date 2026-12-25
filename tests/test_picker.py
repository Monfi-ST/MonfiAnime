"""Elegir solo con Real-Debrid: probar varios, no rendirse pronto y no dejar basura."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from app import config, picker, webapp
from app import main as core
from app.debrid.base import Blocked, NotCached
from app.debrid.realdebrid import RDBusy
from app.parsing.release import parse_release
from app.picker import Picker, PlayError
from app.probe_store import NO_EPISODE, ProbeStatus, ProbeStore
from app.sources.nyaa import NyaaItem


def h(n: int) -> str:
    return f"{n:040x}"


class FakeRD:
    def __init__(self, plan: dict[str, object]) -> None:
        self.plan, self.tries, self.deleted, self.left = plan, [], [], []

    async def obtain(self, infohash, ep, season, timeout, created, fresh=True):  # noqa: ANN001, ANN201, ARG002
        self.tries.append(infohash)
        what = self.plan.get(infohash, "blocked")
        if isinstance(what, list):
            what = what.pop(0) if len(what) > 1 else what[0]
        await asyncio.sleep(0)
        if what == "blocked":
            raise Blocked("35")
        created.append(infohash)
        if what == "slow":
            await asyncio.sleep(0.3)
        if what == "busy":
            raise RDBusy("429", 34)
        if what == "full":
            raise RDBusy("lleno", 21)
        if what == "no":
            raise NotCached("no", 0)
        return f"https://cdn/{infohash}" + ("/roto" if what == "roto" else "")

    async def delete(self, tid: str) -> None:
        self.deleted.append(tid)


def setup(monkeypatch, titles: list[str], plan: dict, statuses: dict | None = None, seeders=10):  # noqa: ANN001, ANN201
    monkeypatch.setattr(config, "RD_TOKEN", "x")
    monkeypatch.setattr(picker, "BUSY_S", 0)
    core._resolved._data.clear()
    pairs = [
        (parse_release(t), NyaaItem(t, h(i), seeders, 10, 0, "1_2", "", False))
        for i, t in enumerate(titles)
    ]
    r = SimpleNamespace(
        ranked=pairs, statuses=dict(statuses or {}), estimates={}, via_tb=set(), no_es=set()
    )
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda q: httpx.Response(404 if q.url.path.endswith("roto") else 206, content=b"x")
        )
    )
    state = SimpleNamespace(
        rd=FakeRD(plan), http=client, store=ProbeStore(":memory:"),
        prober=SimpleNamespace(user_busy=0),
    )  # fmt: skip
    app_ = SimpleNamespace(state=state)
    st = SimpleNamespace(text="", release="")
    p = Picker(app_, r, 1, 1, st, lambda: True)

    def order_of(last: bool, pending: bool = False) -> list[tuple]:
        return webapp.play_order(r, None, last_resort=last, pending=pending)

    return p, order_of, state


T = "[G] Show - 01 [1080p]"


async def test_keeps_trying_past_many_blocked(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 30, {h(25): "ok"})
    found = await p.search(order, None)
    assert found.it.infohash == h(25)
    assert s.store.get(h(3)) == ProbeStatus.BLOCKED and s.store.get(h(25)) == ProbeStatus.CACHED
    assert s.prober.user_busy == 0


async def test_uncached_ones_do_not_stay_in_the_account(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 4, {h(0): "no", h(1): "no", h(2): "no", h(3): "ok"})
    found = await p.search(order, None)
    assert found.it.infohash == h(3)
    assert sorted(s.rd.deleted) == [h(0), h(1), h(2)]


async def test_preferred_wins_even_if_slower_and_losers_clean_up(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 3, {h(0): "slow", h(1): "ok", h(2): "no"})
    assert (await p.search(order, None)).it.infohash == h(0)
    await asyncio.sleep(0.05)
    assert h(2) in s.rd.deleted


async def test_known_good_after_a_few_better_ones(monkeypatch) -> None:
    es = "[G] Show - 01 [1080p][Español]"
    p, order, s = setup(monkeypatch, [es] * 20 + [T], {h(20): "ok"}, {h(20): ProbeStatus.CACHED})
    assert (await p.search(order, None)).it.infohash == h(20)
    assert len(s.rd.tries) <= picker.BETTER_TRIES + picker.PARALLEL + 1


async def test_dead_link_goes_to_the_next(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 2, {h(0): "roto", h(1): "ok"})
    assert (await p.search(order, None)).it.infohash == h(1)
    assert s.store.get(h(0)) == ProbeStatus.UNAVAILABLE


async def test_too_many_requests_retries_the_same(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T], {h(0): ["busy", "ok"]})
    assert (await p.search(order, None)).it.infohash == h(0)


async def test_full_account_says_so(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 5, {h(i): "full" for i in range(5)})
    with pytest.raises(PlayError, match="demasiadas descargas"):
        await p.search(order, None)
    assert s.prober.user_busy == 0


async def test_nothing_ready_downloads_the_popular_one(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 3, {h(i): "no" for i in range(3)})
    rel, it = p.r.ranked[1]
    p.r.ranked[1] = (rel, replace(it, seeders=200))
    steps = [NotCached("x", 40), "https://cdn/ok"]
    asked = []

    async def resolve(app_, infohash, ep, season, retry=False):  # noqa: ANN001, ANN202, ARG001
        asked.append(infohash)
        x = steps.pop(0)
        if isinstance(x, Exception):
            raise x
        return x

    monkeypatch.setattr(core, "_resolve_any", resolve)
    found = await p.search(order, None)
    assert set(asked) == {h(1)} and found.url == "https://cdn/ok"
    assert "40 %" in p.st.text


async def test_all_blocked_explains(monkeypatch) -> None:
    p, order, _ = setup(monkeypatch, [T] * 7, {})
    with pytest.raises(PlayError, match="7 bloqueados"):
        await p.search(order, None)


def test_missing_episode_does_not_condemn_the_pack() -> None:
    now = [0.0]
    s = ProbeStore(":memory:", clock=lambda: now[0])
    s.set(h(1), ProbeStatus.DEAD, f"{NO_EPISODE} 3 dentro del torrent")
    s.set(h(2), ProbeStatus.DEAD, "magnet_error")
    now[0] = 3 * 3600
    assert s.get(h(1)) is None and s.get(h(2)) == ProbeStatus.DEAD


async def test_broken_model_gives_up() -> None:
    from app.subs.translate.local import LocalLLM, TranslateError

    ai = SimpleNamespace(available=True, busy=0, last_used=0, url="http://x", model="m", parallel=1)

    async def ensure(client) -> None:  # noqa: ANN001, ARG001
        return None

    ai.ensure = ensure
    calls = []

    def reply(q: httpx.Request) -> httpx.Response:
        calls.append(q)
        return httpx.Response(200, json={"message": {"content": '{"lines": ["cortado'}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    with pytest.raises(TranslateError, match="no responde bien"):
        await LocalLLM(client, ai, parallel=1).translate(["hola"] * 200, "x")
    assert len(calls) <= 20


async def test_mpv_does_not_wait_forever_for_subs(monkeypatch) -> None:
    calls = []

    class FakePlayer:
        async def osd(self, text, ms=0):  # noqa: ANN001, ARG002
            calls.append(text)

        async def is_paused(self) -> bool:
            return True

        async def resume(self) -> None:
            calls.append("resume")

        async def add_sub(self, path, label):  # noqa: ANN001, ARG002
            calls.append(label)
            return True

    monkeypatch.setattr(webapp, "MAX_PAUSE_S", -1)
    job = SimpleNamespace(
        key="k", searched=asyncio.Event(), translate_done=asyncio.Event(), candidates=[],
        translated="t.srt",
    )  # fmt: skip
    job.searched.set()
    subs = SimpleNamespace(
        offers_embedded=lambda j: False, offers_translation=lambda j: True,
        translation=SimpleNamespace(progress={}, live={}),
    )  # fmt: skip
    st = webapp.PlayState(id=1, paused=True)
    app_ = SimpleNamespace(state=SimpleNamespace(subs=subs, player=FakePlayer(), play=st))
    task = asyncio.create_task(webapp.feed_subs(app_, st, job))
    await asyncio.sleep(0.2)
    assert "resume" in calls and webapp.SLOW_SUBS in calls and not st.paused
    job.translate_done.set()
    await task
    assert calls[-2] == "Español (IA)"  # y al estar, entran igual


async def test_all_blocked_get_a_second_chance(monkeypatch) -> None:
    """24/12/2026: los 35 torrents en rojo y el de DKB funcionaba en Stremio."""
    web = "[Erai-raws] Show - 01 [1080p NF WEB-DL][MultiSub]"
    titles = [web] * 12 + ["[DKB] Show - 01 [1080p][Multi-Subs]"]
    p, order, s = setup(monkeypatch, titles, {h(12): "ok"})
    now = [1000.0]
    s.store.clock = lambda: now[0]
    for i in range(13):
        s.store.set(h(i), ProbeStatus.BLOCKED, "addMagnet 35")
        p.r.statuses[h(i)] = ProbeStatus.BLOCKED
    now[0] += picker.RECHECK_S + 1
    assert (await p.search(order, None)).it.infohash == h(12)
    assert s.rd.tries[0] == h(12)  # los que no son WEB-DL, primero
    assert s.store.get(h(12)) == ProbeStatus.CACHED


async def test_just_blocked_insists_once_with_a_few(monkeypatch) -> None:
    p, order, s = setup(monkeypatch, [T] * 20, {})
    for i in range(20):
        s.store.set(h(i), ProbeStatus.BLOCKED)
        p.r.statuses[h(i)] = ProbeStatus.BLOCKED
    with pytest.raises(PlayError):
        await p.search(order, None)
    assert len(s.rd.tries) == len(set(s.rd.tries)) == picker.INSIST


async def test_momentary_block_is_overcome(monkeypatch) -> None:
    """25/12/2026: los 12 salían bloqueados y al recargar ya funcionaba."""
    p, order, s = setup(monkeypatch, [T] * 5, {h(1): ["blocked", "ok"]})
    assert (await p.search(order, None)).it.infohash == h(1)
    assert s.store.get(h(1)) == ProbeStatus.CACHED


def test_downloaded_in_the_account_beats_an_old_block(monkeypatch) -> None:
    p, _, s = setup(monkeypatch, [T] * 3, {})
    s.store.set(h(0), ProbeStatus.BLOCKED, "Real-Debrid 451 en /torrents/addMagnet: x")
    s.store.set(h(1), ProbeStatus.BLOCKED, "Real-Debrid 451 en /unrestrict/link: x")
    st = core.statuses_for(s.store, p.r.ranked, {h(0), h(1)})
    assert st == {h(0): ProbeStatus.CACHED, h(1): ProbeStatus.BLOCKED}
    assert s.store.get(h(0)) == ProbeStatus.CACHED


async def test_choosing_a_blocked_one_asks_again(monkeypatch) -> None:
    p, _, s = setup(monkeypatch, [T], {})
    s.store.set(h(0), ProbeStatus.BLOCKED, "x")
    s.tb = SimpleNamespace(active=False)

    async def resolve(*_a, **_kw) -> str:
        return f"https://cdn/{h(0)}"

    s.rd.resolve = resolve
    assert await p.download(h(0)) == f"https://cdn/{h(0)}"
    assert s.store.get(h(0)) == ProbeStatus.CACHED
