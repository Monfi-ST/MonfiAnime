"""Dos listas (Pendientes / Algún día), temporadas que vuelven y el instalador."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx

from app import foryou, setup, sync
from app.watchlist import Watchlist

from .test_foryou import _entry, _media, _profile


def test_moving_between_lists(tmp_path) -> None:
    w = Watchlist(tmp_path / "w.json")
    w.add("1", {"title": "A"})
    w.add("2", {"title": "B", "later": True})
    w.add("1", {"title": "A", "later": True})
    assert [(x["id"], x["later"]) for x in w.items()] == [("1", True), ("2", True)]
    w.add("2", {"later": False})
    assert w.load()["2"]["later"] is False and w.load()["2"]["title"] == "B"


def test_old_entries_are_pending_and_the_last_move_wins_on_sync() -> None:
    old = {"1": {"id": "1", "ts": 5.0, "title": "A"}}  # de antes de tener dos listas
    new = {"1": {"id": "1", "ts": 9.0, "title": "A", "later": True}}
    for a, b in ((old, new), (new, old)):
        assert sync.merge_watchlist(a, b, {})["1"]["later"] is True


async def test_coming_seasons_follow_the_chain(monkeypatch) -> None:
    """Vista la 1ª: la 2ª (acabada, sin marcar) no es noticia; la 3ª, anunciada, sí."""

    def info(i, status, rel=(), fmt="TV"):  # noqa: ANN001, ANN202
        return {"id": i, "status": status, "format": fmt, "title": {"romaji": f"T{i}"},
                "relations": {"edges": [{"relationType": "SEQUEL",
                                         "node": {"id": n, "type": "ANIME"}} for n in rel]}}  # fmt: skip

    table = {
        2: info(2, "FINISHED", [3, 4]), 3: info(3, "NOT_YET_RELEASED"),
        4: info(4, "NOT_YET_RELEASED", fmt="MUSIC"),
    }  # fmt: skip

    async def details(self, ids):  # noqa: ANN001, ANN202
        return {i: table[i] for i in ids if i in table}

    monkeypatch.setattr(foryou.Feed, "details", details)
    p = _profile([_entry(1, score=9)], {1: _media(1, rel=[("SEQUEL", 2)])})
    st = SimpleNamespace(mine={"shown": {}, "hidden": {}})
    feed = foryou.Feed(None, st, p, [], set())
    assert [(m["id"], a) for m, a in await feed.coming()] == [(3, 1)]
    reel = await feed.soon(False)
    assert reel["kind"] == "soon" and reel["why"]["title"] == "Anime 1"
    st.mine["hidden"]["3"] = 1
    assert await foryou.Feed(None, st, p, [], set()).coming() == []


async def test_install_runs_in_order_and_keeps_going(tmp_path, monkeypatch) -> None:
    pending, ran = tmp_path / "setup.json", []
    monkeypatch.setattr(setup, "INSTALL_PENDING", pending)
    monkeypatch.setattr(setup, "jobs", {})
    pending.write_text(json.dumps({"mpv": True, "ai": True}))

    async def mpv() -> None:
        ran.append(setup.install_state())
        setup.jobs["mpv"] = {"state": "error", "step": "no", "pct": 0}

    async def ai(app_) -> None:  # noqa: ANN001, ARG001
        # Si el PC se apaga aquí, al volver sigue con la IA y no vuelve a pedir permiso para MPV.
        ran.append(json.loads(pending.read_text()))
        setup.jobs["ai"] = {"state": "done", "step": "Listo", "pct": 100}

    monkeypatch.setattr(setup, "_install_mpv", mpv)
    monkeypatch.setattr(setup, "_setup_ai", ai)
    await setup.resume(None)
    assert ran[0]["active"] and [x["state"] for x in ran[0]["items"]] == ["queued", "queued"]
    assert ran[1] == {"ai": True}
    assert not setup.install_state()["active"] and not pending.exists()


async def test_download_survives_cuts(tmp_path, monkeypatch) -> None:
    async def now(_s) -> None:  # noqa: ANN001
        return None

    monkeypatch.setattr(setup.asyncio, "sleep", now)
    asked = []

    def reply(q: httpx.Request) -> httpx.Response:
        asked.append(q.headers.get("range"))
        if len(asked) == 1:
            raise httpx.ReadError("corte")
        return httpx.Response(206, content=b"cde", headers={"content-length": "3"})

    dest, job = tmp_path / "x.part", {}
    dest.write_bytes(b"ab")
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    await setup._retry(job, "Bajando", lambda: setup._download(client, "http://x/z", dest, job))
    assert asked == ["bytes=2-", "bytes=2-"] and dest.read_bytes() == b"abcde"
    assert job["pct"] == 100 and job["step"] == "Bajando"


def test_errors_are_readable() -> None:
    assert "internet" in setup.friendly(httpx.ConnectError("x"))
    assert "espacio" in setup.friendly(OSError(28, "No space left"))
    assert setup.friendly(RuntimeError("tal cual")) == "tal cual"
