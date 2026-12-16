"""Cliente TorBox con respuestas reales (Judas, Super no Ura S01E09) y degradación a solo RD."""

import copy
import json
from pathlib import Path

import httpx
import pytest

from app.debrid.base import DebridError, NotCached
from app.debrid.ratelimit import RateLimiter
from app.debrid.torbox import TorBox

FIX = Path(__file__).parent / "fixtures"
CHECK = json.loads((FIX / "torbox_checkcached.json").read_text("utf-8"))
CREATE = json.loads((FIX / "torbox_createtorrent.json").read_text("utf-8"))
ITEM = json.loads((FIX / "torbox_mylist_item.json").read_text("utf-8"))
DL = json.loads((FIX / "torbox_requestdl.json").read_text("utf-8"))
JUDAS = "7f9597b56e0c4f47200d3479d726f558dc6f1c0c"
NONE = "0" * 40


class FakeTB:
    def __init__(self, mine: list | None = None, item: dict | None = None, status: int = 200):
        self.mine = mine or []
        self.item = item or ITEM
        self.status = status
        self.calls: list[str] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/v1/api")
        self.calls.append(path)
        if self.status != 200:
            return httpx.Response(self.status, json={"success": False, "error": "AUTH_ERROR"})
        if path == "/torrents/checkcached":
            assert req.url.params["list_files"] == "true"
            return httpx.Response(200, json=CHECK)
        if path == "/torrents/mylist":
            if "id" in req.url.params:
                return httpx.Response(200, json=self.item)
            return httpx.Response(200, json={"success": True, "data": self.mine})
        if path == "/torrents/createtorrent":
            assert b"magnet%3A%3Fxt%3Durn%3Abtih%3A" in req.content
            return httpx.Response(200, json=CREATE)
        if path == "/torrents/requestdl":
            assert req.url.params["token"] == "key" and "authorization" not in req.headers
            return httpx.Response(200, json=DL)
        if path == "/user/me":
            return httpx.Response(200, json={"success": True, "data": self.me})
        return httpx.Response(404, json={"success": False})

    me: dict = {"plan": 2, "premium_expires_at": "2099-01-01T00:00:00Z"}


def _tb(fake: FakeTB, key: str = "key") -> TorBox:
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return TorBox(key, client, poll_timeout=0.2, poll_interval=0.05, limiter=RateLimiter(10**6))


async def test_cached_checks_without_adding_and_caches() -> None:
    fake = FakeTB()
    tb = _tb(fake)
    got = await tb.cached([JUDAS, NONE, JUDAS.upper()])
    assert list(got) == [JUDAS] and got[JUDAS][0]["short_name"].endswith("S01E09.mkv")
    assert await tb.cached([JUDAS, NONE]) == got
    assert fake.calls == ["/torrents/checkcached"]  # 2.ª vez: de la caché, nada añadido


async def test_resolve_creates_picks_episode_and_keeps_filename() -> None:
    fake = FakeTB()
    url = await _tb(fake).resolve(JUDAS, 9, 1)
    assert url.startswith("https://") and url.filename == "[Judas] Yanisuu - S01E09.mkv"
    assert fake.calls == ["/torrents/createtorrent", "/torrents/mylist", "/torrents/requestdl"]


async def test_resolve_not_cached_reports_progress() -> None:
    item = copy.deepcopy(ITEM)
    item["data"].update(download_finished=False, download_present=False, progress=0.42,
                        download_state="downloading")  # fmt: skip
    with pytest.raises(NotCached) as e:
        await _tb(FakeTB(item=item)).resolve(JUDAS, 9, 1)
    assert e.value.progress == 42.0


async def test_without_key_is_disabled_and_silent() -> None:
    fake = FakeTB()
    tb = _tb(fake, key="")
    await tb.check_account()
    assert not tb.active and await tb.cached([JUDAS]) == {}
    with pytest.raises(DebridError):
        await tb.resolve(JUDAS, 9, 1)
    assert fake.calls == []


async def test_rejected_key_disables_once(caplog) -> None:
    fake = FakeTB(status=401)
    tb = _tb(fake)
    with pytest.raises(DebridError):
        await tb.cached([JUDAS])
    assert not tb.active and await tb.cached([JUDAS]) == {}
    assert caplog.text.count("TorBox desactivado") == 1
    assert len(fake.calls) == 1


async def test_expired_or_free_plan_disables() -> None:
    fake = FakeTB()
    fake.me = {"plan": 2, "premium_expires_at": "2026-10-07T20:50:05Z"}
    tb = _tb(fake)
    await tb.check_account()
    tb.expires_at = 0.0  # como si ya hubiera pasado la fecha
    assert not tb.active and await tb.cached([JUDAS]) == {}
    free = FakeTB()
    free.me = {"plan": 0}
    tb2 = _tb(free)
    await tb2.check_account()
    assert not tb2.active


def test_logs_redact_torbox_token() -> None:
    import logging

    from app.logs import RedactSecrets

    rec = logging.LogRecord(
        "httpx",
        logging.INFO,
        "",
        0,
        'HTTP Request: GET %s "200"',
        ("https://x/requestdl?token=abc-123&file_id=0",),
        None,
    )
    RedactSecrets().filter(rec)
    assert rec.getMessage() == 'HTTP Request: GET https://x/requestdl?token=***&file_id=0 "200"'
