import asyncio
from pathlib import Path

import httpx

from app import config
from app.sources import nyaa

XML = (Path(__file__).parent / "fixtures" / "nyaa_frieren_s2_05.xml").read_text("utf-8")


def test_parse_rss() -> None:
    items = nyaa.parse_rss(XML)
    assert len(items) == 6
    erai = next(i for i in items if i.title.startswith("[Erai-raws]") and "1080p" in i.title)
    assert len(erai.infohash) == 40 and erai.infohash == erai.infohash.lower()
    assert erai.category == "1_2"
    assert erai.size > 1024**2
    assert erai.url.startswith("https://nyaa.si/view/")


def test_size() -> None:
    assert nyaa._size("1.5 GiB") == int(1.5 * 1024**3)
    assert nyaa._size("700.0 MiB") == 700 * 1024**2
    assert nyaa._size("") == 0


def test_clean_query() -> None:
    assert (
        nyaa.clean_query("Frieren: Beyond Journey's End Season 2") == "Frieren Beyond End Season 2"
    )
    assert (
        nyaa.clean_query("Re:Zero kara Hajimeru Isekai Seikatsu")
        == "Re Zero kara Hajimeru Isekai Seikatsu"
    )
    assert nyaa.clean_query("Kaijuu 8-gou") == "Kaijuu 8 gou"


def test_build_queries_season_2() -> None:
    qs = nyaa.build_queries(
        ["Sousou no Frieren 2nd Season", "Frieren: Beyond Journey's End Season 2"], 5, 2
    )
    Q = nyaa.Query
    assert qs[:3] == [
        Q(
            "(Sousou no Frieren) (05|S02E05)",
            (
                Q("Sousou no Frieren 05", (Q("Sousou no Frieren 2nd Season 05"),)),
                Q("Sousou no Frieren S02E05"),
            ),
        ),
        Q(
            "(Frieren Beyond End) (05|S02E05)",
            (
                Q("Frieren Beyond End 05", (Q("Frieren Beyond End Season 2 05"),)),
                Q("Frieren Beyond End S02E05"),
            ),
        ),
        Q("(Sousou no Frieren 2nd Season)|(Frieren Beyond End Season 2)"),
    ]


def test_build_queries_single_title_and_movie() -> None:
    Q = nyaa.Query
    assert nyaa.build_queries(["One Piece"], 1100, 1) == [
        Q("(One Piece) (1100|S01E1100)", (Q("One Piece 1100"), Q("One Piece S01E1100"))),
        Q("One Piece"),
    ]
    assert nyaa.build_queries(["Chainsaw Man: Reze-hen", "Chainsaw Man Movie"], None, None) == [
        Q(
            "(Chainsaw Man Reze hen)|(Chainsaw Man Movie)",
            (Q("Chainsaw Man Reze hen"), Q("Chainsaw Man Movie")),
        )
    ]


def _rss(prefix: str, n: int) -> str:
    items = "".join(
        f"<item><title>{prefix} {i}</title><guid>https://nyaa.si/view/{i}</guid>"
        f"<nyaa:infoHash>{prefix[0]}{i:039d}</nyaa:infoHash><nyaa:seeders>1</nyaa:seeders>"
        "<nyaa:size>1 GiB</nyaa:size></item>"
        for i in range(n)
    )
    return f'<rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa"><channel>{items}</channel></rss>'


async def test_search_many_dedup_and_cache() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.params["q"])
        return httpx.Response(200, text=XML)

    nyaa._cache._data.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await nyaa.search_many(client, [nyaa.Query("a"), nyaa.Query("b")])
        await nyaa.search_many(client, [nyaa.Query("a")])
    assert len(items) == 6
    assert calls == ["a", "b"]


async def test_capped_query_is_split() -> None:
    responses = {"grouped": _rss("g", 75), "part1": _rss("p", 10), "part2": _rss("q", 3)}
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.params["q"])
        return httpx.Response(200, text=responses[req.url.params["q"]])

    nyaa._cache._data.clear()
    q = nyaa.Query("grouped", (nyaa.Query("part1"), nyaa.Query("part2")))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await nyaa.search_many(client, [q])
    assert sorted(calls) == ["grouped", "part1", "part2"]
    assert len(items) == 88


async def test_uncapped_query_is_not_split() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.params["q"])
        return httpx.Response(200, text=_rss("g", 40))

    nyaa._cache._data.clear()
    q = nyaa.Query("grouped", (nyaa.Query("part1"),))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await nyaa.search_many(client, [q])
    assert calls == ["grouped"]


async def test_retry_on_429(monkeypatch) -> None:
    monkeypatch.setattr(nyaa, "RETRY_DELAYS", (0, 0))
    attempts = []

    def handler(req: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(429) if len(attempts) < 3 else httpx.Response(200, text=XML)

    nyaa._cache._data.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert len(await nyaa.search(client, "x")) == 6
    assert len(attempts) == 3


async def test_search_error_returns_empty() -> None:
    nyaa._cache._data.clear()
    transport = httpx.MockTransport(lambda req: httpx.Response(503))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await nyaa.search(client, "x") == []
        assert nyaa._cache.get(("x", "1_0")) is None


# --- paginación HTML ----------------------------------------------------------

HTML_FIXTURE = (Path(__file__).parent / "fixtures" / "nyaa_html_page2.html").read_text("utf-8")


def _html(prefix: str, n: int) -> str:
    rows = "".join(
        f'<tr class="default"><td><a href="/?c=1_2" title="x"></a></td>'
        f'<td colspan="2"><a href="/view/{i}" title="{prefix} {i}">{prefix} {i}</a></td>'
        f'<td class="text-center"><a href="magnet:?xt=urn:btih:{prefix[0]}{i:039d}"></a></td>'
        f'<td class="text-center">1.0 GiB</td><td class="text-center" data-timestamp="1">d</td>'
        f'<td class="text-center">5</td><td class="text-center">1</td><td class="text-center">9</td></tr>'
        for i in range(n)
    )
    return f"<table><tbody>{rows}</tbody></table>"


def test_parse_html_fixture() -> None:
    items = nyaa.parse_html(HTML_FIXTURE)
    assert len(items) == 75
    first = items[0]
    assert first.title == "[BDMV] Eiga Chuunibyou demo Koi ga Shitai! Take on Me (USBD)"
    assert first.infohash == "df8720a355fc5de57771d51c5e1f04722263e656"
    assert first.category == "1_2" and first.trusted
    assert first.size > 20 * 1024**3
    assert first.url == "https://nyaa.si/view/1095343"
    assert all(len(i.infohash) == 40 for i in items)


def _paged_handler(pages: dict[int, int], calls: list, delay: float = 0.0):
    """RSS con 75 resultados; HTML con `pages[p]` filas por página."""

    async def handler(req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if p.get("page") == "rss":
            calls.append(("rss", p["q"]))
            return httpx.Response(200, text=_rss("r", 75))
        page = int(p["p"])
        calls.append(("html", page))
        if delay:
            await asyncio.sleep(delay)
        return httpx.Response(200, text=_html(chr(ord("a") + page), pages.get(page, 0)))

    return handler


async def test_capped_leaf_paginates_until_exhausted(monkeypatch) -> None:
    monkeypatch.setattr(config, "NYAA_MAX_PAGES", 10)
    calls: list = []
    nyaa._cache._data.clear()
    transport = httpx.MockTransport(_paged_handler({2: 75, 3: 75, 4: 20}, calls))
    async with httpx.AsyncClient(transport=transport) as client:
        items = await nyaa.search_many(client, [nyaa.Query("solo titulo")])
    assert [c for c in calls if c[0] == "html"] == [("html", 2), ("html", 3), ("html", 4)]
    assert len(items) == 75 + 75 + 75 + 20


async def test_pagination_respects_max_pages(monkeypatch) -> None:
    monkeypatch.setattr(config, "NYAA_MAX_PAGES", 3)
    calls: list = []
    nyaa._cache._data.clear()
    transport = httpx.MockTransport(_paged_handler({p: 75 for p in range(2, 15)}, calls))
    async with httpx.AsyncClient(transport=transport) as client:
        await nyaa.search_many(client, [nyaa.Query("q")])
    assert [c[1] for c in calls if c[0] == "html"] == [2, 3]


async def test_query_with_parts_splits_instead_of_paginating(monkeypatch) -> None:
    calls: list = []
    nyaa._cache._data.clear()
    transport = httpx.MockTransport(_paged_handler({2: 10}, calls))
    q = nyaa.Query("grupo", (nyaa.Query("parte"),))
    async with httpx.AsyncClient(transport=transport) as client:
        await nyaa.search_many(client, [q])
    # El grupo se divide; solo la parte (hoja) llena se pagina.
    assert calls == [("rss", "grupo"), ("rss", "parte"), ("html", 2)]


async def test_pagination_budget_returns_partial_and_continues(monkeypatch) -> None:
    monkeypatch.setattr(config, "NYAA_MAX_PAGES", 4)
    calls: list = []
    nyaa._cache._data.clear()
    transport = httpx.MockTransport(_paged_handler({2: 75, 3: 75, 4: 75}, calls, delay=0.15))
    async with httpx.AsyncClient(transport=transport) as client:
        items = await nyaa.search_many(client, [nyaa.Query("q")], budget=0.2)
        assert 75 <= len(items) < 75 * 4  # no esperó a todas las páginas
        await asyncio.sleep(0.6)  # sigue en segundo plano y deja las páginas en caché
        assert nyaa._cache.get(("q", "1_0", 4)) is not None
        full = await nyaa.search_many(client, [nyaa.Query("q")], budget=0.2)
    assert len(full) == 75 * 4


async def test_pagination_stops_on_error(monkeypatch) -> None:
    monkeypatch.setattr(config, "NYAA_MAX_PAGES", 10)
    nyaa._cache._data.clear()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("page") == "rss":
            return httpx.Response(200, text=_rss("r", 75))
        return (
            httpx.Response(200, text=_html("b", 75))
            if req.url.params["p"] == "2"
            else httpx.Response(500)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        items = await nyaa.search_many(client, [nyaa.Query("q")])
    assert len(items) == 150


def test_build_queries_roman_numeral_title_uses_base_and_season_packs() -> None:
    qs = nyaa.build_queries(["Cyberpunk: Edgerunners II"], 1, 2)
    texts = [q.text for q in qs]
    assert "(Cyberpunk Edgerunners) (01|S02E01)" in texts
    assert "(Cyberpunk Edgerunners) (S02|Season|2nd)" in texts
    assert "Cyberpunk Edgerunners II" in texts  # packs con el título de Kitsu
