import httpx

from app import config, foryou, names, webapp
from app.watch import History
from app.watchlist import Watchlist

from .test_main import _client


def _edge(role, ch, va):  # noqa: ANN001, ANN202
    pic = {"large": "https://img/x.jpg"}
    return {"role": role, "node": {"id": ch, "name": {"full": f"P{ch}"}, "image": pic},
            "voiceActors": [{"id": va, "name": {"full": f"Voz{va}"}, "image": pic}]}  # fmt: skip


def _media(i, *, cast=(), recs=(), rel=(), genres=("Romance",)) -> dict:  # noqa: ANN001
    return {
        "id": i, "idMal": i * 10, "title": {"romaji": f"Anime {i}", "english": None},
        "genres": list(genres), "coverImage": {"large": "p"}, "bannerImage": None,
        "characters": {"edges": [_edge("MAIN", *c) for c in cast]},
        "recommendations": {"nodes": [
            {"rating": v, "mediaRecommendation": {"id": n, "type": "ANIME", "isAdult": False}}
            for n, v in recs]},
        "relations": {"edges": [
            {"relationType": t, "node": {"id": n, "type": "ANIME", "format": "TV"}}
            for t, n in rel]},
    }  # fmt: skip


def _entry(i, eps=12, score=None) -> dict:  # noqa: ANN001
    return {"id": str(i), "title": f"Anime {i}", "total": 12, "score": score,
            "eps": {str(n): {"done": True, "ts": 1} for n in range(1, eps + 1)}}  # fmt: skip


def _profile(entries, media) -> foryou.Profile:  # noqa: ANN001
    return foryou.Profile(entries, {e["id"]: int(e["id"]) for e in entries}, media)


def test_voices_need_two_different_stories() -> None:
    media = {
        1: _media(1, cast=[(11, 7), (12, 8)], rel=[("SEQUEL", 2)]),
        2: _media(2, cast=[(11, 7)], rel=[("PREQUEL", 1)]),  # mismo personaje, 2ª temporada
        3: _media(3, cast=[(31, 8)]),
    }
    p = _profile([_entry(1), _entry(2), _entry(3)], media)
    assert [(v["name"], v["total"]) for v in p.voices()] == [("Voz8", 2)]


def test_recommendations_follow_your_scores() -> None:
    media = {1: _media(1, recs=[(50, 100), (2, 900)]), 2: _media(2, recs=[(60, 100), (70, 1)])}
    p = _profile([_entry(1, score=9.5), _entry(2, score=5)], media)
    assert [(i, why) for _, i, why in p.recommended()] == [(50, 1), (60, 2)]  # ni vistos ni 1 voto


def test_sequels_only_of_finished_ones() -> None:
    media = {1: _media(1, rel=[("SEQUEL", 5)]), 2: _media(2, rel=[("SEQUEL", 6)])}
    assert _profile([_entry(1), _entry(2, eps=3)], media).sequels() == [(5, 1)]


def _video(name, **kw) -> dict:  # noqa: ANN001, ANN003
    link = f"https://v.animethemes.moe/{name}.webm"
    return {"link": link, "resolution": 1080, "nc": False, "size": 9} | kw


def test_themes_without_spoilers_and_best_video() -> None:
    def theme(slug, *entries):  # noqa: ANN001, ANN202
        return {"type": slug[:2], "slug": slug, "song": {"title": {"romaji": "S"}},
                "animethemeentries": list(entries)}  # fmt: skip

    def entry(*v, eps="1-12", **kw):  # noqa: ANN002, ANN003, ANN202
        return {"episodes": eps, "spoiler": False, "nsfw": False, "videos": {"nodes": list(v)}} | kw

    out = foryou.themes_from({"animethemes": [
        theme("OP1", entry(_video("a"), _video("b", nc=True), _video("c", nc=True, size=5))),
        theme("OP2", entry(_video("d"), spoiler=True), entry(_video("e"), eps="13-24")),
        theme("ED1", entry({"link": "https://otra.web/x.webm"})),
        theme("IN1", entry(_video("f"))),
    ]})  # fmt: skip
    assert [(t["slug"], t["video"][-6:], t["from"]) for t in out] == [
        ("OP1", "c.webm", 1),
        ("OP2", "e.webm", 13),
    ]


def test_feed_end_to_end(tmp_path, monkeypatch) -> None:
    media = {
        i: _media(i, cast=[(i * 10, 7)], recs=[(100 + i, 50)], rel=[("SEQUEL", 200 + i)])
        for i in range(1, 7)
    }

    async def ids(_c, entries):  # noqa: ANN001, ANN202
        return {k: int(k) for k in entries}

    async def query(_c, q, v):  # noqa: ANN001, ANN202
        def new(i):  # noqa: ANN001, ANN202
            rel = [("PREQUEL", 999)] if i == 101 else []  # 2ª temporada de algo que no has visto
            return _media(i, rel=rel) | {"status": "FINISHED", "trailer": None, "isAdult": i == 102}

        return {"Page": {"media": [media.get(i) or new(i) for i in v["ids"]]}}

    async def themes(_c, _st, mal):  # noqa: ANN001, ANN202
        return [{"slug": "OP1", "type": "OP", "song": "S", "artist": "A", "from": f,
                 "video": f"https://v.animethemes.moe/{mal}-{f}.webm"} for f in (1, 9)]  # fmt: skip

    monkeypatch.setattr(foryou, "_known_ids", ids)
    monkeypatch.setattr(foryou, "_query", query)
    monkeypatch.setattr(foryou, "_themes", themes)
    monkeypatch.setattr(foryou, "_season", lambda _r: _none())
    host = {"host": f"127.0.0.1:{config.PORT}"}
    auth = host | {"x-monfi-token": webapp.TOKEN}
    with _client(monkeypatch) as c:
        webapp.state(c.app)
        h = c.app.state.history = History(tmp_path / "h.json")
        c.app.state.watchlist = Watchlist(tmp_path / "w.json")
        few = c.get("/api/foryou", headers=host).json()
        assert few["items"] == [] and few["need"] == foryou.MIN_SEEN
        h.add_seen([{"id": str(i), "title": f"Anime {i}", "total": 12} for i in range(1, 6)])
        h.mark("6", "upto", 3, {"title": "Anime 6", "total": 12})
        c.post("/api/foryou", json={"action": "hide", "anilist": 103}, headers=auth)
        got: list[dict] = []
        for _ in range(12):
            r = c.get("/api/foryou", params={"skip": "|".join(x["key"] for x in got)}, headers=host)
            got += r.json()["items"]
        keys = [x["key"] for x in got]
        assert len(keys) == len(set(keys)) and got[0]["kind"] == "theme"
        assert {x["kind"] for x in got} == {"theme", "guess", "voice", "rec", "sequel"}
        assert not any("60-9.webm" in k for k in keys)  # opening de episodios que no has visto
        recs = {x["anime"]["anilist"] for x in got if x["kind"] == "rec"}
        assert recs == {104, 105, 106}
        assert 206 not in {x["anime"]["anilist"] for x in got if x["kind"] == "sequel"}
        for x in got:
            if x["kind"] == "guess":
                assert len({o["text"] for o in x["options"]}) == 4
                assert x["options"][x["right"]]["text"] == names.shown(x["anime"])


async def _none() -> list[int]:
    return []


async def test_theme_index_is_fetched_once(tmp_path) -> None:
    asked = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path.rsplit("/", 1)[-1])
        if req.url.path.endswith("manifest.json"):
            return httpx.Response(200, json=[{"malID": 5, "id": 77}, {"malID": None, "id": 78}])
        return httpx.Response(200, json={"animethemes": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        st = foryou.Store(tmp_path)
        for mal in (5, 5, 6):
            assert await foryou._themes(http, st, mal) == []
        assert asked == ["manifest.json", "77.json"]
        assert "5" in foryou.Store(tmp_path).themes  # queda en disco
