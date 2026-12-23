import httpx
import pytest

from app import config, library, webapp
from app.watch import History
from app.watchlist import Watchlist

from .test_main import _client


@pytest.mark.parametrize(
    ("line", "want"),
    [
        ("Shigatsu wa Kimi no Uso - 9.4", ("Shigatsu wa Kimi no Uso", 9.4)),
        ("12. Toradora! (6,5)", ("Toradora!", 6.5)),
        ("• Naruto: 10/10", ("Naruto", 10.0)),
        ("Horimiya 8.8", ("Horimiya", 8.8)),
        ("Golden Time\t8", ("Golden Time", 8.0)),
        ("ReLIFE", ("ReLIFE", None)),
        ("White Album 2", ("White Album 2", None)),  # números que son del título
        ("Mob Psycho 100", ("Mob Psycho 100", None)),
        ("86", ("86", None)),
        ("White Album 2 - 8", ("White Album 2", 8.0)),
        ("---", None),
        ("", None),
    ],
)
def test_parse_line(line, want) -> None:
    assert library.parse_line(line) == want


def _kitsu(i: int, title: str, users: int, subtype: str = "TV", **titles) -> dict:
    a = {"canonicalTitle": title, "titles": titles, "userCount": users, "subtype": subtype,
         "episodeCount": 12}  # fmt: skip
    return {"id": str(i), "attributes": a}


def test_best_prefers_the_series_over_its_movie_and_flags_doubts() -> None:
    film = _kitsu(1, "Eiga Go-toubun", 8000, "movie", en_jp="Gotoubun no Hanayome")
    tv = _kitsu(2, "5-toubun no Hanayome", 9000, en_jp="Gotoubun no Hanayome")
    assert [x["id"] for x in library.best("Gotoubun no Hanayome", [film, tv])] == ["2", "1"]
    part = library.best("bunny girl senpai", [_kitsu(3, "Seishun Buta Bunny Girl Senpai no X", 9)])
    assert library.MAYBE <= part[0]["sim"] < library.SURE
    assert library.best("Rompiendo el hielo", [_kitsu(4, "Ougon Bat", 9)])[0]["sim"] < library.MAYBE


async def test_seasons_follow_the_chain_but_only_finished(monkeypatch) -> None:
    chain = {1: [(2, "FINISHED")], 2: [(3, "FINISHED")], 3: [(4, "NOT_YET_RELEASED")]}

    async def query(_c, _q, v):  # noqa: ANN001, ANN202
        def edge(i, st):  # noqa: ANN001, ANN202
            return {"relationType": "SEQUEL",
                    "node": {"id": i, "type": "ANIME", "format": "TV", "status": st}}  # fmt: skip

        media = [{"id": i, "relations": {"edges": [edge(*n) for n in chain.get(i, [])]}}
                 for i in v["ids"]]  # fmt: skip
        return {"Page": {"media": media}}

    async def to_ani(_c, ids):  # noqa: ANN001, ANN202
        return {"100": 1}

    async def to_kitsu(_c, ids):  # noqa: ANN001, ANN202
        return {i: _kitsu(100 + i, f"T{i}", 5) for i in ids}

    monkeypatch.setattr(library, "_query", query)
    monkeypatch.setattr(library, "kitsu_to_anilist", to_ani)
    monkeypatch.setattr(library, "anilist_to_kitsu", to_kitsu)
    out = await library.seasons(None, ["100"])
    assert [(x["id"], x["of"]) for x in out] == [("102", "100"), ("103", "100")]


def test_seen_leaves_continue_watching_and_keeps_score(tmp_path) -> None:
    h = History(tmp_path / "h.json")
    h.mark("1", "upto", 2, {"title": "A", "total": 12})
    h.add_seen([
        {"id": "2", "title": "B", "total": 3, "score": 9.4},
        {"id": "3", "title": "Peli", "film": True, "total": 1},
        {"id": "4", "title": "Sin total"},
    ])  # fmt: skip
    assert [x["id"] for x in h.recent()] == ["1"]
    done = {x["id"]: x for x in h.finished()}
    assert set(done) == {"2", "3", "4"} and done["2"]["score"] == 9.4 and done["2"]["watched"] == 3
    h.rate("2", 8)
    h.mark("2", "unwatched", 3, {})  # ya no está terminado: vuelve a "Seguir viendo", con su nota
    assert "2" in [x["id"] for x in h.recent()] and h.entry("2")["score"] == 8
    assert h.rate("99", 5) == {}


def test_library_api(tmp_path, monkeypatch) -> None:
    host = {"host": f"127.0.0.1:{config.PORT}"}
    auth = host | {"x-monfi-token": webapp.TOKEN}
    with _client(monkeypatch) as c:
        webapp.state(c.app)
        c.app.state.history = History(tmp_path / "h.json")
        c.app.state.watchlist = Watchlist(tmp_path / "w.json")
        c.app.state.watchlist.add("7", {"title": "X"})
        items = [{"id": "7", "title": "X", "total": 2, "score": 9}, {"id": "../x"}, "mal"]
        assert c.post("/api/library/import", json={"items": items}, headers=host).status_code == 403
        r = c.post("/api/library/import", json={"items": items}, headers=auth).json()
        assert r["added"] == 1 and c.app.state.watchlist.items() == []
        bad = c.post("/api/library/rate", json={"kitsu_id": "7", "score": 11}, headers=auth)
        assert bad.status_code == 400
        ok = c.post("/api/library/rate", json={"kitsu_id": "7", "score": 7.55}, headers=auth).json()
        assert 7.5 <= ok["score"] <= 7.6
        assert c.get("/api/library", headers=host).json()["items"][0]["score"] == ok["score"]


async def test_match_survives_kitsu_failing() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "Naruto" in req.url.params["filter[text]"]:
            return httpx.Response(200, json={"data": [_kitsu(20, "Naruto", 9999)]})
        return httpx.Response(200, json={"data": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        out = await library.match(http, "Naruto - 10\n\nNo existe esto")
    assert [(x["level"], x["score"]) for x in out] == [("sure", 10.0), ("none", None)]


def test_ova_never_wins_silently_and_tv_suffix_counts() -> None:
    ova = _kitsu(1, "Yamada-kun", 5000, "ONA")
    ova["attributes"]["episodeCount"] = 1
    tv = _kitsu(2, "Yamada-kun (TV)", 9000)
    assert library.best("Yamada-kun", [ova, tv])[0]["id"] == "2"


async def test_match_asks_anilist_when_kitsu_only_has_specials(monkeypatch) -> None:
    special = _kitsu(1, "Ore wo Suki: Game Set", 900, "OVA")
    tv = _kitsu(2, "Ore wo Suki na no wa", 9000)
    ranma = [_kitsu(3, "Ranma 1/2", 9000), _kitsu(4, "Ranma 1/2 (2024)", 5000)]

    def reply(q):  # noqa: ANN001, ANN202
        asked = q.url.params["filter[text]"]
        data = {"Ore wo Suki": [special], "Ranma 1/2": ranma, "Oresuki en ingles": []}[asked]
        return httpx.Response(200, json={"data": data})

    async def query(_c, _q, v):  # noqa: ANN001, ANN202
        m = {"id": 9, "title": {"romaji": "Ore wo Suki", "english": None},
             "synonyms": ["Oresuki en ingles"]}  # fmt: skip
        return {"Page": {"media": [m]}}

    async def to_kitsu(_c, _ids):  # noqa: ANN001, ANN202
        return {9: tv}

    monkeypatch.setattr(library, "_query", query)
    monkeypatch.setattr(library, "anilist_to_kitsu", to_kitsu)
    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    got = await library.match(client, "Ore wo Suki - 7\nOresuki en ingles\nRanma 1/2 - 7")
    assert [(x["options"][0]["id"], x["level"]) for x in got] == [
        ("2", "sure"), ("2", "sure"), ("3", "maybe"),
    ]  # fmt: skip


async def test_long_lists_wait_when_anilist_cuts(monkeypatch) -> None:
    replies = [
        httpx.Response(429, headers={"retry-after": "0"}),
        httpx.Response(200, json={"data": {"Page": {"media": []}}}),
    ]
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda q: replies.pop(0)))
    assert await library._patient(client, "q", {}) == {"Page": {"media": []}}


async def test_manual_search_takes_the_title_as_is(monkeypatch) -> None:
    async def none(*_a):  # noqa: ANN002, ANN202
        return []

    monkeypatch.setattr(library, "_second_opinion", none)
    asked = []

    def reply(q):  # noqa: ANN001, ANN202
        asked.append(q.url.params["filter[text]"])
        return httpx.Response(200, json={"data": [_kitsu(1, "A - 9", 5)]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    got = await library.match(client, " A - 9 ", one_title=True)
    assert asked == ["A - 9"] and got[0]["score"] is None and got[0]["options"][0]["id"] == "1"
