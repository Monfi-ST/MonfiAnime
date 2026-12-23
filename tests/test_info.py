import httpx

from app import config, info
from app.discover import ANILIST
from app.watchlist import Watchlist

from .test_main import _client

HOST = {"host": f"127.0.0.1:{config.PORT}"}


def _node(i: int, title: str, **kw) -> dict:
    return {"id": i, "type": "ANIME", "format": "TV", "status": "FINISHED", "seasonYear": 2023,
            "episodes": 12, "title": {"romaji": title, "english": None},
            "coverImage": {"large": f"p{i}"}} | kw  # fmt: skip


MEDIA = {  # recorte de la respuesta real de AniList (Sousou no Frieren)
    "id": 154587, "title": {"romaji": "Sousou no Frieren", "native": "葬送のフリーレン"},
    "status": "FINISHED", "source": "MANGA", "season": "FALL", "seasonYear": 2023,
    "duration": 24, "format": "TV", "startDate": {"year": 2023, "month": 9, "day": 29},
    "studios": {"edges": [{"isMain": False, "node": {"id": 245, "name": "Toho"}},
                          {"isMain": True, "node": {"id": 11, "name": "MADHOUSE"}}]},
    "nextAiringEpisode": None,
    "relations": {"edges": [
        {"relationType": "SOURCE", "node": _node(1, "Manga", type="MANGA", format="MANGA")},
        {"relationType": "CHARACTER", "node": _node(2, "Yuusha", format="MUSIC")},
        {"relationType": "SIDE_STORY", "node": _node(3, "Mahou", format="ONA")},
        {"relationType": "SEQUEL", "node": _node(182255, "Sousou no Frieren 2nd Season")},
        {"relationType": "SEQUEL", "node": _node(9, "Golden Land", status="NOT_YET_RELEASED",
                                                 seasonYear=None)},
    ]},
    "characters": {"pageInfo": {"hasNextPage": True}, "edges": [
        {"role": "MAIN", "node": {"id": 7, "name": {"full": "Frieren"}, "image": {"medium": "f"}},
         "ja": [{"id": 112215, "name": {"full": "Atsumi Tanezaki"}, "image": {"medium": "a"}}],
         "es": []}]},
}  # fmt: skip


def test_info_splits_prequel_sequel_and_related() -> None:
    i = info.info_from(MEDIA)
    assert i["prequels"] == []
    assert [x["anilist"] for x in i["sequels"]] == [182255, 9]
    assert i["sequels"][1]["status_txt"] == "Anunciado"
    assert [(x["title"], x["label"]) for x in i["others"]] == [("Mahou", "Historia paralela")]
    assert (i["studios"], i["producers"]) == (["MADHOUSE"], ["Toho"])
    assert (i["season"], i["source"]) == ("Otoño 2023", "Manga")
    c = i["cast"]["items"][0]
    assert (c["ja"]["name"], c["es"], c["main"]) == ("Atsumi Tanezaki", None, True)
    assert i["cast"]["more"]


async def test_anilist_id_uses_mapping_then_exact_title() -> None:
    info._ids._data.clear()

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).startswith(ANILIST):
            return httpx.Response(200, json={"data": {"Page": {"media": [
                {"id": 1, "seasonYear": 2026, "title": {"romaji": "Show 2nd Season"}},
                {"id": 2, "seasonYear": 2020, "title": {"romaji": "Show"}}]}}})  # fmt: skip
        maps = [{"attributes": {"externalSite": "anilist/anime", "externalId": "55"}}]
        return httpx.Response(200, json={"data": maps if "/10/" in req.url.path else []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        assert await info.anilist_id(c, "10", "x", "") == 55
        assert await info.anilist_id(c, "11", "Show", "2020") == 2
        assert await info.anilist_id(c, "12", "Show", "2011") is None  # otro año: no es ese


def test_staff_roles_and_known_marks() -> None:
    def edge(n: dict, who: str) -> dict:
        return {"characterRole": "MAIN", "node": n,
                "characters": [{"name": {"full": who}, "image": None}]}  # fmt: skip

    s = info.staff_from({"id": 5, "name": {"full": "A"}, "characterMedia": {"edges": [
        edge(_node(1, "Mob Psycho 100"), "Tome"), edge(_node(1, "Mob Psycho 100"), "Tome"),
        edge(_node(2, "Spy x Family"), "Anya"), edge(_node(3, "Otro"), "X"),
        edge(_node(4, "Hentai", isAdult=True), "Y")]}})  # fmt: skip
    assert [r["character"] for r in s["roles"]] == ["Tome", "Anya", "X"]
    known = info.mark_known(
        s["roles"], [{"title": "Mob Psycho 100"}], [{"title": "", "anilist": 2}]
    )
    assert [r["mine"] for r in known] == ["seen", "pending", ""]


def test_watchlist_store(tmp_path) -> None:
    w = Watchlist(tmp_path / "w.json")
    w.add("1", {"title": "A", "poster": "p", "x": "no"})
    w.add("2", {"title": "B"})
    w.add("1", {"anilist": 9})  # completar datos no cambia el orden ni borra nada
    assert [e["id"] for e in w.items()] == ["2", "1"]
    e = w.load()["1"]
    assert (e["title"], e["anilist"], "x" in e) == ("A", 9, False)
    w.remove("2")
    assert [e["id"] for e in w.items()] == ["1"]


def test_watchlist_api_needs_token_and_empties_on_watched(tmp_path, monkeypatch) -> None:
    from app import webapp

    auth = HOST | {"x-monfi-token": webapp.TOKEN}
    with _client(monkeypatch) as c:
        c.app.state.watchlist = Watchlist(tmp_path / "w.json")
        webapp.state(c.app)
        c.app.state.history = webapp.History(tmp_path / "h.json")
        body = {"kitsu_id": "7", "on": True, "title": "A"}
        assert c.post("/api/watchlist", json=body, headers=HOST).status_code == 403
        assert len(c.post("/api/watchlist", json=body, headers=auth).json()["items"]) == 1
        c.post("/api/progress", json={"kitsu_id": "7", "action": "upto", "ep": 2}, headers=auth)
        assert c.get("/api/watchlist", headers=HOST).json()["items"] == []


def test_airing_from() -> None:
    now = 1_798_000_000
    m = {"status": "RELEASING", "episodes": 12,
         "nextAiringEpisode": {"episode": 8, "airingAt": now + 60}}  # fmt: skip
    assert info.airing_from(m, now)["aired"] == 7
    late = info.airing_from(m, now + 120)  # salió con la consulta aún en caché
    assert (late["aired"], late["next"]["episode"]) == (8, 9)
    end = {"year": 2026, "month": 12, "day": 20}
    f = {"status": "FINISHED", "episodes": 12, "nextAiringEpisode": None, "endDate": end}
    assert (info.airing_from(f, now)["aired"], info.airing_from(f, now)["recent"]) == (12, True)
    assert not info.airing_from(f | {"endDate": end | {"month": 10}}, now)["recent"]
    n = {"status": "NOT_YET_RELEASED", "episodes": 12, "nextAiringEpisode": None}
    assert info.airing_from(n, now)["aired"] == 0


async def test_known_ids_asks_kitsu_only_once(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(info, "_IDS_PATH", tmp_path / "ids.json")
    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        assert req.url.params["filter[id]"] == "10"
        maps = [{"id": "m", "attributes": {"externalSite": "anilist/anime", "externalId": "55"}}]
        rel = {"mappings": {"data": [{"type": "mappings", "id": "m"}]}}
        anime = {"id": "10", "relationships": rel}
        return httpx.Response(200, json={"data": [anime], "included": maps})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        for _ in range(2):
            info._ids._data.clear()
            assert await info._known_ids(c, {"10": None, "11": 7}) == {"10": 55, "11": 7}
    assert len(asked) == 1
