from types import SimpleNamespace

import httpx

from app import webapp
from app.watch import History, resume_at, summary


def test_old_entries_count_as_watched_up_to_last_episode() -> None:
    s = summary({"id": "1", "ep": 4}, total=12)
    assert s["watched"] == 4 and s["next"] == 5 and s["resume"] is None


def test_new_entry_is_not_marked_watched_on_open(tmp_path) -> None:
    h = History(tmp_path / "h.json")
    h.save("1", {"title": "X", "ep": 5})  # abrir el 5 no marca del 1 al 5
    s = summary(h.entry("1"), 12)
    assert s["watched"] == 0 and s["next"] == 1


def test_position_resume_and_done(tmp_path) -> None:
    h = History(tmp_path / "h.json")
    h.mark("1", "upto", 3, {"title": "X"})
    assert not h.set_pos("1", 4, 600, 1420)
    s = summary(h.entry("1"), 12)
    assert s["watched"] == 3 and s["next"] == 4 and s["resume"] == {"pos": 600, "dur": 1420}
    assert resume_at(h.entry("1"), 4) == 595
    assert h.set_pos("1", 4, 1300, 1420)  # pasado el 85 %: visto
    s = summary(h.entry("1"), 12)
    assert s["watched"] == 4 and s["next"] == 5 and s["resume"] is None
    assert resume_at(h.entry("1"), 4) is None


def test_mark_actions(tmp_path) -> None:
    h = History(tmp_path / "h.json")
    h.mark("1", "upto", 6, {"title": "X", "poster": "p"})
    h.mark("1", "unwatched", 6, {})
    s = summary(h.entry("1"), 12)
    assert s["watched"] == 5 and s["next"] == 6
    h.mark("1", "upto", 2, {})  # "voy por el 2": lo de después deja de estar visto
    assert summary(h.entry("1"), 12)["watched"] == 2
    h.mark("1", "upto", 12, {})
    s = summary(h.entry("1"), 12)
    assert s["complete"] and s["next"] is None
    h.mark("1", "reset", None, {})
    assert h.entry("1") == {}


def test_recent_includes_progress(tmp_path) -> None:
    h = History(tmp_path / "h.json")
    h.mark("1", "upto", 2, {"title": "X", "total": 10})
    [it] = h.recent()
    assert it["title"] == "X" and it["watched"] == 2 and it["next"] == 3 and it["total"] == 10


def test_search_params_whitelist() -> None:
    p = webapp.search_params("frieren", "TV", "finished", "2023", "fantasy", "rating")
    assert p["filter[text]"] == "frieren" and p["filter[subtype]"] == "TV"
    assert p["filter[categories]"] == "fantasy" and p["sort"] == "-averageRating,id"
    p = webapp.search_params("", "x", "y", "19", "<script>", "")
    assert p == {"page[limit]": 20, "sort": "popularityRank,id"}


async def test_search_goes_on_page_by_page() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        off = int(req.url.params.get("page[offset]", 0))
        data = [{"id": str(i), "attributes": {}} for i in range(off, min(off + 20, 45))]
        links = {"next": "x"} if off + 20 < 45 else {}
        return httpx.Response(200, json={"data": data, "links": links, "meta": {"count": 45}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(http=http)))
        seen, offset = [], 0
        while offset is not None:
            r = await webapp.api_search(req, genre="romance", offset=offset)
            seen += [x["id"] for x in r["results"]]
            offset = r["next"]
    assert seen == [str(i) for i in range(45)] and r["total"] == 45


def test_relations_from_kitsu() -> None:
    data = {
        "data": [
            {"attributes": {"role": "sequel"},
             "relationships": {"destination": {"data": {"type": "anime", "id": "3"}}}},
            {"attributes": {"role": "adaptation"},
             "relationships": {"destination": {"data": {"type": "manga", "id": "9"}}}},
            {"attributes": {"role": "prequel"},
             "relationships": {"destination": {"data": {"type": "anime", "id": "1"}}}},
        ],
        "included": [
            {"id": "1", "type": "anime", "attributes": {"canonicalTitle": "Frieren",
                                                       "startDate": "2023-09-29"}},
            {"id": "3", "type": "anime", "attributes": {"canonicalTitle": "Frieren 3rd Season",
                                                       "startDate": "2027-10-31"}},
            {"id": "9", "type": "manga", "attributes": {}},
        ],
    }  # fmt: skip
    items = webapp.relations_from(data)
    assert [(x["id"], x["label"]) for x in items] == [
        ("1", "Temporada anterior"),
        ("3", "Siguiente temporada"),
    ]


def test_unmarking_the_only_episode_leaves_no_entry(tmp_path) -> None:
    h = History(tmp_path / "h.json")
    h.mark("1", "watched", 5, {"title": "A"})
    h.mark("1", "watched", 7, {})
    assert summary(h.mark("1", "unwatched", 7, {}))["watched"] == 1
    assert h.mark("1", "unwatched", 5, {}) == {}
    assert h.recent() == []
