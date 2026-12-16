import httpx
import pytest

from app.debrid.ratelimit import RateLimiter
from app.debrid.realdebrid import (
    Blocked,
    Dead,
    NotCached,
    RDBusy,
    RDError,
    RealDebrid,
    Unavailable,
    pick_file,
    selected_links,
)

HASH = "a" * 40

BATCH_FILES = [
    {"id": 1, "path": "/[SubsPlease] Oshi no Ko S3 - 01 (1080p) [AAAA1111].mkv", "bytes": 1000},
    {"id": 2, "path": "/[SubsPlease] Oshi no Ko S3 - 02 (1080p) [BBBB2222].mkv", "bytes": 1000},
    {"id": 3, "path": "/[SubsPlease] Oshi no Ko S3 - 03 (1080p) [CCCC3333].mkv", "bytes": 1000},
    {"id": 4, "path": "/Extras/NCOP.mkv", "bytes": 100},
    {"id": 5, "path": "/readme.txt", "bytes": 1},
]


class FakeRD:
    """Simula la API de RD con un único torrent."""

    def __init__(self, files, existing=None, cached=True, errors=None, status=None) -> None:
        self.files = [dict(f, selected=0) for f in files]
        self.torrents = existing or []
        self.cached = cached
        self.calls: list[str] = []
        self.status = status or "waiting_files_selection"
        # {prefijo de ruta: (http, error_code)} → esa llamada devuelve error
        self.errors = errors or {}

    def _info(self, tid: str) -> dict:
        t = next((t for t in self.torrents if t["id"] == tid), None)
        if t and "info" in t:
            return t["info"]
        sel = [f for f in self.files if f["selected"]]
        links = (
            [f"https://real-debrid.com/d/{f['id']}" for f in sel]
            if self.status == "downloaded"
            else []
        )
        return {
            "id": tid,
            "status": self.status,
            "progress": 0,
            "files": self.files,
            "links": links,
        }

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/rest/1.0")
        self.calls.append(f"{req.method} {path}")
        for prefix, err in list(self.errors.items()):
            if path.startswith(prefix):
                http, code, *times = err  # (http, code[, nº de veces que falla])
                if times:
                    if times[0] <= 0:
                        continue
                    self.errors[prefix] = (http, code, times[0] - 1)
                return httpx.Response(http, json={"error": "err", "error_code": code})
        if path == "/torrents":
            return httpx.Response(
                200, json=[{k: v for k, v in t.items() if k != "info"} for t in self.torrents]
            )
        if path == "/torrents/addMagnet":
            self.torrents.append({"id": "NEW", "hash": HASH, "status": "waiting_files_selection"})
            return httpx.Response(201, json={"id": "NEW", "uri": "x"})
        if path.startswith("/torrents/info/"):
            return httpx.Response(200, json=self._info(path.rsplit("/", 1)[1]))
        if path.startswith("/torrents/selectFiles/"):
            ids = set(httpx.QueryParams(req.content.decode())["files"].split(","))
            for f in self.files:
                f["selected"] = int(str(f["id"]) in ids)
            self.status = "downloaded" if self.cached else "downloading"
            return httpx.Response(204)
        if path.startswith("/torrents/delete/"):
            tid = path.rsplit("/", 1)[1]
            self.torrents = [t for t in self.torrents if t["id"] != tid]
            return httpx.Response(204)
        if path == "/unrestrict/link":
            link = httpx.QueryParams(req.content.decode())["link"]
            return httpx.Response(200, json={"download": link.replace("/d/", "/dl/")})
        return httpx.Response(404, json={"error": "unknown", "error_code": 0})


def _rd(fake: FakeRD, timeout: float = 0.5) -> RealDebrid:
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return RealDebrid(
        "tok",
        client,
        poll_timeout=timeout,
        poll_interval=0.01,
        limiter=RateLimiter(10**6),
        add_limiter=RateLimiter(10**6),
    )


def test_pick_file_batch() -> None:
    files = [dict(f, selected=1) for f in BATCH_FILES]
    assert pick_file(files, 2, 3)["id"] == 2
    assert pick_file(files, 9, 3) is None
    single = [{"id": 7, "path": "/movie.mkv", "bytes": 5}, {"id": 8, "path": "/x.nfo", "bytes": 1}]
    assert pick_file(single, 4, None)["id"] == 7


def test_pick_file_skips_movies_in_series_pack() -> None:
    # Judas "Seasons 1-2 + Movies 1-2": la película (más grande) también parsea como "01".
    files = [
        {"id": 1, "path": "/[Judas] Chuunibyou - Movies/[Judas] Chuunibyou Movie 01.mkv", "bytes": 9},
        {"id": 2, "path": "/[Judas] Chuunibyou - Movies/Movie 01 Extras/NCED 01.mkv", "bytes": 1},
        {"id": 3, "path": "/[Judas] Chuunibyou demo Koi ga Shitai! - S1/[Judas] Chuunibyou S1 - 01.mkv", "bytes": 5},
        {"id": 4, "path": "/[Judas] Chuunibyou demo Koi ga Shitai! - S2 - Ren/[Judas] Chuunibyou S2 - 01.mkv", "bytes": 5},
    ]  # fmt: skip
    assert pick_file(files, 1, 1)["id"] == 3
    assert pick_file(files, 1, 2)["id"] == 4


def test_pick_file_multiseason_by_folder() -> None:
    files = [
        {"id": 1, "path": "/Show/Season 1/Show - 05.mkv", "bytes": 10},
        {"id": 2, "path": "/Show/Season 2/Show - 05.mkv", "bytes": 10},
    ]
    assert pick_file(files, 5, 2)["id"] == 2


def test_selected_links_mapping() -> None:
    info = {
        "files": [{"id": 1, "selected": 0}, {"id": 2, "selected": 1}, {"id": 3, "selected": 1}],
        "links": ["L2", "L3"],
    }
    assert [(f["id"], link) for f, link in selected_links(info)] == [(2, "L2"), (3, "L3")]


async def test_resolve_new_batch_selects_all_videos() -> None:
    fake = FakeRD(BATCH_FILES)
    url = await _rd(fake).resolve(HASH, 2, 3)
    assert url == "https://real-debrid.com/dl/2"
    assert [f["id"] for f in fake.files if f["selected"]] == [1, 2, 3, 4]
    assert "POST /torrents/addMagnet" in fake.calls


async def test_resolve_reuses_existing_torrent() -> None:
    files = [dict(f, selected=1) for f in BATCH_FILES[:3]]
    info = {
        "id": "OLD",
        "status": "downloaded",
        "files": files,
        "links": ["L1", "https://real-debrid.com/d/2", "L3"],
    }
    fake = FakeRD(
        BATCH_FILES,
        existing=[{"id": "OLD", "hash": HASH.upper(), "status": "downloaded", "info": info}],
    )
    url = await _rd(fake).resolve(HASH, 2, 3)
    assert url == "https://real-debrid.com/dl/2"
    assert "POST /torrents/addMagnet" not in fake.calls


async def test_resolve_existing_without_episode_adds_again() -> None:
    files = [dict(BATCH_FILES[0], selected=1), dict(BATCH_FILES[1], selected=0)]
    info = {"id": "OLD", "status": "downloaded", "files": files, "links": ["L1"]}
    fake = FakeRD(
        BATCH_FILES, existing=[{"id": "OLD", "hash": HASH, "status": "downloaded", "info": info}]
    )
    url = await _rd(fake).resolve(HASH, 2, 3)
    assert url == "https://real-debrid.com/dl/2"
    assert "POST /torrents/addMagnet" in fake.calls


async def test_resolve_not_cached_raises_503() -> None:
    fake = FakeRD(BATCH_FILES, cached=False)
    with pytest.raises(NotCached) as e:
        await _rd(fake).resolve(HASH, 2, 3)
    assert e.value.status_code == 503
    assert not any(c.startswith("DELETE") for c in fake.calls)


async def test_resolve_episode_missing_deletes_new_torrent() -> None:
    fake = FakeRD(BATCH_FILES)
    with pytest.raises(Dead):
        await _rd(fake).resolve(HASH, 9, 3)
    assert "DELETE /torrents/delete/NEW" in fake.calls


async def test_bad_token() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(RDError) as e:
        await RealDebrid("bad", client).resolve(HASH, 1, 1)
    assert e.value.status_code == 401


async def test_resolve_dead_magnet_deletes_new_torrent() -> None:
    fake = FakeRD(BATCH_FILES, status="magnet_error")
    with pytest.raises(Dead):
        await _rd(fake).resolve(HASH, 2, 3)
    assert "DELETE /torrents/delete/NEW" in fake.calls


@pytest.mark.parametrize("where", ["/torrents/addMagnet", "/unrestrict/link"])
async def test_infringing_35_is_blocked(where: str) -> None:
    fake = FakeRD(BATCH_FILES, errors={where: (451, 35)})
    with pytest.raises(Blocked) as e:
        await _rd(fake).resolve(HASH, 2, 3)
    assert e.value.code == 35
    if where == "/unrestrict/link":
        assert "DELETE /torrents/delete/NEW" in fake.calls


@pytest.mark.parametrize(("code", "pause"), [(21, 120.0), (36, 1800.0)])
async def test_busy_codes(code: int, pause: float) -> None:
    fake = FakeRD(BATCH_FILES, errors={"/torrents/addMagnet": (503, code)})
    with pytest.raises(RDBusy) as e:
        await _rd(fake).resolve(HASH, 2, 3)
    assert e.value.retry_after == pause


async def test_429_is_retried(monkeypatch) -> None:
    monkeypatch.setattr("app.debrid.realdebrid.RETRY_DELAYS", (0, 0))
    hits = []

    def handler(req: httpx.Request) -> httpx.Response:
        hits.append(1)
        return httpx.Response(429) if len(hits) < 3 else httpx.Response(200, json=[])

    rd = RealDebrid("t", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert await rd.account_torrents() == []
    assert len(hits) == 3


async def test_account_list_is_cached_and_invalidated() -> None:
    fake = FakeRD(BATCH_FILES, existing=[{"id": "X", "hash": "B" * 40, "status": "downloaded"}])
    rd = _rd(fake)
    assert await rd.downloaded_hashes() == {"b" * 40}
    await rd.downloaded_hashes()
    assert fake.calls.count("GET /torrents") == 1
    await rd.delete("X")
    await rd.downloaded_hashes()
    assert fake.calls.count("GET /torrents") == 2


async def test_rate_limiter_waits_when_full(monkeypatch) -> None:
    now = [0.0]
    limiter = RateLimiter(2, period=60, clock=lambda: now[0])
    slept: list[float] = []

    async def fake_sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    monkeypatch.setattr("app.debrid.ratelimit.asyncio.sleep", fake_sleep)
    for _ in range(3):
        await limiter.acquire()
    assert slept == [60.0]


async def test_rate_limiter_burst_window(monkeypatch) -> None:
    now = [0.0]
    limiter = RateLimiter(240, period=60, clock=lambda: now[0], burst=(3, 1.0))
    slept: list[float] = []

    async def fake_sleep(s: float) -> None:
        slept.append(s)
        now[0] += s

    monkeypatch.setattr("app.debrid.ratelimit.asyncio.sleep", fake_sleep)
    for _ in range(7):
        await limiter.acquire()
    # 3 inmediatas, luego esperas de 1 s por cada tanda de 3.
    assert slept == [1.0, 1.0]


async def test_add_magnet_uses_its_own_limiter() -> None:
    class Counting(RateLimiter):
        def __init__(self) -> None:
            super().__init__(10**6)
            self.n = 0

        async def acquire(self) -> None:
            self.n += 1

    add = Counting()
    fake = FakeRD(BATCH_FILES)
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    rd = RealDebrid("t", client, poll_interval=0.01, limiter=RateLimiter(10**6), add_limiter=add)
    await rd.resolve(HASH, 2, 3)
    assert add.n == 1


async def test_add_magnet_429_pauses_without_fast_retries() -> None:
    fake = FakeRD(BATCH_FILES, errors={"/torrents/addMagnet": (429, 34)})
    with pytest.raises(RDBusy) as e:
        await _rd(fake).resolve(HASH, 2, 3)
    assert fake.calls.count("POST /torrents/addMagnet") == 1
    assert e.value.retry_after == 60.0


# --- error 19 (hoster_unavailable) -------------------------------------------


@pytest.fixture
def no_wait(monkeypatch) -> None:
    monkeypatch.setattr("app.debrid.realdebrid.UNAVAILABLE_RETRY", 0)


def _old_downloaded() -> list[dict]:
    files = [dict(f, selected=1) for f in BATCH_FILES[:3]]
    links = [f"https://real-debrid.com/d/{f['id']}" for f in files]
    info = {"id": "OLD", "status": "downloaded", "files": files, "links": links}
    return [{"id": "OLD", "hash": HASH, "status": "downloaded", "info": info}]


async def test_19_once_is_retried(no_wait) -> None:
    fake = FakeRD(
        BATCH_FILES, existing=_old_downloaded(), errors={"/unrestrict/link": (503, 19, 1)}
    )
    assert await _rd(fake).resolve(HASH, 2, 3) == "https://real-debrid.com/dl/2"
    assert fake.calls.count("POST /unrestrict/link") == 2
    assert not any(c.startswith(("DELETE", "POST /torrents/addMagnet")) for c in fake.calls)


async def test_19_twice_regenerates_torrent(no_wait) -> None:
    fake = FakeRD(
        BATCH_FILES, existing=_old_downloaded(), errors={"/unrestrict/link": (503, 19, 2)}
    )
    assert await _rd(fake).resolve(HASH, 2, 3) == "https://real-debrid.com/dl/2"
    # Borra el torrent viejo de la cuenta, lo vuelve a añadir y selecciona los vídeos.
    i_del = fake.calls.index("DELETE /torrents/delete/OLD")
    assert fake.calls.index("POST /torrents/addMagnet") > i_del
    assert any(c.startswith("POST /torrents/selectFiles/NEW") for c in fake.calls)
    assert fake.calls.count("POST /unrestrict/link") == 3


async def test_19_persistent_raises_unavailable_and_cleans_up(no_wait) -> None:
    fake = FakeRD(BATCH_FILES, existing=_old_downloaded(), errors={"/unrestrict/link": (503, 19)})
    with pytest.raises(Unavailable) as e:
        await _rd(fake).resolve(HASH, 2, 3)
    assert e.value.status_code == 503
    assert "DELETE /torrents/delete/OLD" in fake.calls
    assert "DELETE /torrents/delete/NEW" in fake.calls  # lo re-añadido también se limpia


async def test_19_regeneration_respects_time_budget(no_wait) -> None:
    fake = FakeRD(
        BATCH_FILES,
        existing=_old_downloaded(),
        errors={"/unrestrict/link": (503, 19, 2)},
        cached=False,
    )
    with pytest.raises(NotCached):  # tras regenerar ya no está en caché: no se cuelga
        await _rd(fake, timeout=0.05).resolve(HASH, 2, 3)
