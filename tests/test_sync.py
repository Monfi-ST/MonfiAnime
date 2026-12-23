import json
import random
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import config, sync, webapp
from app.watch import History, summary
from app.watchlist import Watchlist

from .test_main import _client


class FakeDrive:
    """La API de Google en memoria."""

    def __init__(self) -> None:
        self.files: dict[str, dict] = {}
        self.down = self.revoked = False
        self.reads = self.clock = 0
        self.form: dict = {}

    def http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    def put(self, name: str, body: bytes) -> str:
        fid = f"f{len(self.files)}"
        self.files[fid] = {"id": fid, "name": name}
        self.set(fid, body)
        return fid

    def set(self, fid: str, body: bytes) -> None:
        self.clock += 1
        self.files[fid] |= {"body": body, "modifiedTime": str(self.clock), "size": str(len(body))}

    def handle(self, r: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("sin red")
        url = str(r.url).split("?")[0]
        if url == sync.TOKEN_URL:
            self.form = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            if self.revoked:
                return httpx.Response(400, json={"error": "invalid_grant"})
            j = {"access_token": "acc", "expires_in": 3600, "scope": sync.SCOPE}
            if self.form["grant_type"] == "authorization_code":
                j["refresh_token"] = "ref"
            return httpx.Response(200, json=j)
        assert r.headers["authorization"] == "Bearer acc"
        fid = url.rsplit("/", 1)[-1]
        if url == sync.ABOUT:
            return httpx.Response(200, json={"user": {"emailAddress": "yo@example.com"}})
        if r.method == "PATCH":
            self.set(fid, r.content)
        elif r.method == "POST":
            assert json.loads(r.content)["parents"] == ["appDataFolder"]
            return httpx.Response(200, json={"id": self.put(json.loads(r.content)["name"], b"")})
        elif fid in self.files:
            self.reads += 1
            return httpx.Response(200, content=self.files[fid]["body"])
        elif r.url.params["spaces"] == "appDataFolder":
            keep = ("id", "name", "modifiedTime", "size")
            files = [{k: f[k] for k in keep} for f in self.files.values()]
            return httpx.Response(200, json={"files": files})
        return httpx.Response(200, json={})


@pytest.fixture(autouse=True)
def _client_json(monkeypatch) -> None:
    client = {"client_id": "cid", "client_secret": "sec"}
    monkeypatch.setattr(sync, "google_client", lambda: client)


class PC:
    """Un PC con su perfil, conectado a `cloud`."""

    def __init__(self, base, name: str, cloud: FakeDrive) -> None:  # noqa: ANN001
        d = base / name
        d.mkdir()
        self.app = SimpleNamespace(state=SimpleNamespace(http=cloud.http()))
        webapp.state(self.app)
        self.h = self.app.state.history = History(d / "history.json")
        self.w = self.app.state.watchlist = Watchlist(d / "watchlist.json")
        self.s = sync.Sync(self.app, d / "sync.json")
        self.s._save(refresh="ref")
        self.cloud = cloud

    async def sync(self) -> None:
        await self.s.run()

    def watched(self, kid: str = "1") -> list[int]:
        eps = summary(self.h.entry(kid))["eps"]
        return sorted(int(n) for n, v in eps.items() if v["done"])


def _pcs(tmp_path) -> tuple[PC, PC]:  # noqa: ANN001
    cloud = FakeDrive()
    return PC(tmp_path, "pc", cloud), PC(tmp_path, "portatil", cloud)


async def _round(*pcs: PC) -> None:
    for _ in range(2):
        for p in pcs:
            await p.sync()


async def test_progress_travels_and_merges_by_episode(tmp_path) -> None:
    a, b = _pcs(tmp_path)
    a.h.mark("1", "upto", 3, {"title": "X", "poster": "p", "total": 12})
    await _round(a, b)
    assert b.watched() == [1, 2, 3] and b.h.entry("1")["title"] == "X"
    a.h.mark("1", "watched", 4, {})  # los dos avanzan sin haberse visto
    b.h.set_pos("1", 5, 600, 1400)
    await _round(a, b)
    for p in (a, b):
        assert p.watched() == [1, 2, 3, 4]
        assert summary(p.h.entry("1"))["resume"] == {"pos": 600, "dur": 1400}
    assert a.h.load() == b.h.load()
    files = a.cloud.files.values()
    assert len(files) == 2 and sum(len(f["body"]) for f in files) < 5000
    clock, reads = a.cloud.clock, a.cloud.reads
    await _round(a, b)
    assert (a.cloud.clock, a.cloud.reads) == (clock, reads)  # sin cambios no se sube ni se baja


async def test_removed_and_unmarked_do_not_come_back(tmp_path) -> None:
    a, b = _pcs(tmp_path)
    a.h.mark("1", "upto", 3, {"title": "X"})
    a.h.mark("2", "watched", 1, {"title": "Y"})
    a.w.add("9", {"title": "Z"})
    await _round(a, b)
    b.h.remove("2")
    b.h.mark("1", "unwatched", 2, {})
    b.w.remove("9")
    await _round(a, b)
    for p in (a, b):
        assert set(p.h.load()) == {"1"} and p.watched() == [1, 3] and p.w.items() == []
    a.h.mark("2", "watched", 5, {"title": "Y"})  # vuelto a empezar: solo lo nuevo
    a.h.mark("1", "watched", 2, {})
    a.w.add("9", {"title": "Z"})
    await _round(b, a)
    assert b.watched("2") == [5] and b.watched("1") == [1, 2, 3]
    assert [x["id"] for x in b.w.items()] == ["9"]


async def test_started_elsewhere_leaves_pending(tmp_path) -> None:
    a, b = _pcs(tmp_path)
    b.w.add("1", {"title": "X"})
    a.h.save("1", {"title": "X", "ep": 1})
    await _round(a, b)
    assert a.w.items() == [] and b.w.items() == []


async def test_broken_file_or_no_network_never_loses_local(tmp_path) -> None:
    a, b = _pcs(tmp_path)
    a.h.mark("1", "watched", 1, {"title": "X"})
    await _round(a, b)
    a.cloud.put("perfil-malo.json", b'{"v": 1, "history": {"1": {"eps"')
    a.cloud.put("perfil-raro.json", json.dumps(
        {"v": 1, "history": {"1": {"eps": {"7": {"pos": "x", "done": 0}, "a": 1}}, "../x": {}},
         "history_gone": {"1": "ayer"}, "watchlist": []}).encode())  # fmt: skip
    await a.sync()
    assert a.watched() == [1] and set(a.h.load()) == {"1"} and not a.s.error
    a.cloud.down = True
    a.h.mark("1", "watched", 2, {})
    await a.sync()
    assert "Drive" in a.s.error and a.watched() == [1, 2]
    a.cloud.down = False
    await _round(a, b)
    assert not a.s.error and b.watched() == [1, 2]


async def test_closed_session_asks_to_connect_again(tmp_path) -> None:
    a, _ = _pcs(tmp_path)
    a.cloud.revoked = True
    await a.sync()
    assert "vuelve a conectar" in a.s.error and a.s.info()["on"]


async def test_old_watched_mark_does_not_revive_after_reopening(tmp_path) -> None:
    a, b = _pcs(tmp_path)
    a.h.mark("1", "watched", 1, {"title": "X"})
    await _round(a, b)
    a.h.mark("1", "unwatched", 1, {})
    a.h.set_pos("1", 1, 300, 1400)  # lo estás volviendo a ver
    await _round(b, a)
    assert a.watched() == b.watched() == []


def test_merge_does_not_depend_on_order() -> None:
    rnd = random.Random(7)

    def hist() -> dict:
        out = {}
        for k in "123":
            if rnd.random() < 0.8:
                eps = {str(n): {"done": rnd.random() < 0.5, "pos": rnd.randint(0, 9),
                                "ts": rnd.randint(1, 20)} for n in range(1, 5)
                       if rnd.random() < 0.6}  # fmt: skip
                off = {str(n): rnd.randint(1, 20) for n in range(1, 5) if rnd.random() < 0.4}
                last = max([1, *off.values(), *(e["ts"] for e in eps.values())])
                out[k] = {"id": k, "ts": last, "eps": eps, "off": off}
        return out

    for _ in range(400):
        a, b, c = hist(), hist(), hist()
        gone = {k: rnd.randint(1, 20) for k in "123" if rnd.random() < 0.3}
        m = sync.merge_history
        ab = m(a, b, gone)
        assert ab == m(b, a, gone) == m(ab, b, gone) == m(ab, ab, gone)
        assert m(ab, c, gone) == m(a, m(b, c, gone), gone)


def test_connect_with_google(tmp_path, monkeypatch) -> None:
    host = {"host": f"127.0.0.1:{config.PORT}"}
    auth = host | {"x-monfi-token": webapp.TOKEN}
    cloud, opened = FakeDrive(), []
    http = cloud.http()  # antes de que _client cambie httpx.AsyncClient
    monkeypatch.setattr(sync.webbrowser, "open", lambda u: opened.append(u) or True)
    with _client(monkeypatch) as c:
        webapp.state(c.app)
        c.app.state.history = History(tmp_path / "h.json")
        c.app.state.watchlist = Watchlist(tmp_path / "w.json")
        c.app.state.http = http
        assert c.get("/api/sync", headers=host).json()["on"] is False
        assert c.post("/api/sync", json={"action": "connect"}, headers=host).status_code == 403
        c.post("/api/sync", json={"action": "connect"}, headers=auth)
        q = {k: v[0] for k, v in parse_qs(urlsplit(opened[0]).query).items()}
        assert q["scope"] == sync.SCOPE and q["access_type"] == "offline"
        back = "/api/sync/callback"
        assert c.get(back, params={"state": "otro", "code": "c"}, headers=host).status_code == 400
        good = {"state": q["state"], "code": "c"}
        assert c.get(back, params=good, headers={"host": "malo.com"}).status_code == 403
        ok = c.get(back, params=good, headers=host)
        assert ok.status_code == 200, ok.text
        assert c.get(back, params=good, headers=host).status_code == 400  # un solo uso
        r = c.get("/api/sync", headers=host).json()
        assert r["on"] and r["email"] == "yo@example.com" and r["bytes"] and not r["error"]
        assert "ref" not in r.values()
        text = next(iter(cloud.files.values()))["body"].decode()
        assert "token" not in text and "key" not in text and "ref" not in text
        off = c.post("/api/sync", json={"action": "disconnect"}, headers=auth).json()
        assert not off["on"]
