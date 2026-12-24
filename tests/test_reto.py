"""Minijuegos, reto del día y resumen."""

from __future__ import annotations

import random
from datetime import date
from types import SimpleNamespace

import pytest

from app import foryou, resumen, reto, webapp

from .test_foryou import _entry, _profile


def _anime(i: int) -> dict:
    pic = {"large": f"https://s4.anilist.co/{i}.jpg"}
    return {
        "id": i, "idMal": i, "title": {"romaji": f"Anime {i}", "english": f"English {i}"},
        "genres": ["Romance", "Comedy"] if i % 2 else ["Action"], "format": "TV",
        "coverImage": pic, "bannerImage": None, "seasonYear": 2000 + i, "episodes": 12,
        "duration": 24, "averageScore": 75, "studios": {"nodes": [{"name": f"Estudio {i % 6}"}]},
        "scenes": [{"ep": e, "url": f"https://img1.ak.crunchyroll.com/{i}-{e}.jpg"}
                   for e in (1, 6, 12)],
        "characters": {"edges": [
            {"role": "MAIN" if c < 2 else "SUPPORTING",
             "node": {"id": i * 100 + c, "name": {"full": f"P{i}-{c}"}, "gender": "Female",
                      "image": {"large": f"https://s4.anilist.co/c{i}-{c}.jpg"}},
             "voiceActors": [{"id": (i + c) % 9, "name": {"full": f"Voz {(i + c) % 9}"},
                              "image": pic}]} for c in range(5)]},
        "recommendations": {"nodes": []}, "relations": {"edges": []},
    }  # fmt: skip


def _theme(i: int, t: str, at: int = 1) -> dict:
    return {"slug": f"{t}1", "type": t, "song": f"Canción {i}", "artist": f"Grupo {i}", "from": at,
            "video": f"https://v.animethemes.moe/{i}-{t}{at}.webm"}  # fmt: skip


def _game(tmp_path, monkeypatch, n: int = 14, eps=lambda i: 12, seed: int = 1) -> reto.Game:  # noqa: ANN001
    entries = [_entry(i, eps=eps(i), score=5 + i % 9 / 2) for i in range(1, n + 1)]
    prof = _profile(entries, {i: _anime(i) for i in range(1, n + 1)})
    st = foryou.Store(tmp_path / "f")
    st.themes = {str(i): {"at": 0, "t": [_theme(i, "OP"), _theme(i, "ED")]} for i in range(1, n)}

    async def themes(client, st_, mal):  # noqa: ANN001, ANN202
        return [_theme(mal, "OP"), _theme(mal, "OP", 9), _theme(mal, "ED")]

    async def tracks(self, a):  # noqa: ANN001, ANN202
        return [{"url": f"https://audio-ssl.itunes.apple.com/{a}", "track": "t", "artist": "x"}]

    monkeypatch.setattr(foryou, "_themes", themes)
    monkeypatch.setattr(reto.Game, "_tracks", tracks)
    return reto.Game(None, st, prof, random.Random(seed))


@pytest.mark.parametrize("kind", reto.KINDS)
async def test_every_game_has_one_right_answer(kind, tmp_path, monkeypatch) -> None:
    for seed in range(12):
        g = _game(tmp_path, monkeypatch, seed=seed)
        q = await g.one(kind)
        assert q, kind
        texts = [o["text"] for o in q["options"]]
        assert len(set(texts)) == 4 and q["kind"] == kind
        if kind == "parejas":
            assert sorted(q["pairs"]) == [0, 1, 2, 3]
            for left, i in zip(q["left"], q["pairs"], strict=True):
                assert left["text"].split("-")[0][1:] == texts[i].split()[1]
            continue
        good = q["options"][q["right"]]
        a = q["anime"]["anilist"]
        if kind in ("opening", "ending", "mudo", "ost", "escena", "portada", "zoom", "pistas"):
            assert good["text"] == f"English {a}" and good["sub"] == f"Anime {a}"
        elif kind == "personaje":
            assert good["text"].startswith(f"P{a}-")
        elif kind == "intruso":
            assert not good["text"].startswith(f"P{a}-")
            assert all(t.startswith(f"P{a}-") for t in texts if t != good["text"])
        elif kind == "antes":
            assert good["after"] == min(o["after"] for o in q["options"])
        elif kind == "nota":
            notes = [float(o["after"].replace(",", ".")) for o in q["options"]]
            assert notes[q["right"]] == max(notes) and notes.count(max(notes)) == 1
        elif kind == "artista":
            assert good["text"] == f"Grupo {a}"
        elif kind == "estudio":
            assert good["text"] == f"Estudio {a % 6}"


async def test_nothing_from_episodes_you_have_not_seen(tmp_path, monkeypatch) -> None:
    for seed in range(25):
        g = _game(tmp_path, monkeypatch, eps=lambda i: 4, seed=seed)
        assert (await g.opening())["media"]["url"].endswith("OP1.webm")
        assert (await g.escena())["media"]["url"].endswith("-1.jpg")


async def test_a_batch_does_not_repeat(tmp_path, monkeypatch) -> None:
    g = _game(tmp_path, monkeypatch, n=20)
    items = await g.fill(reto.day_kinds(random.Random(3)), reto.PER_DAY)
    assert len(items) == reto.PER_DAY == len({q["key"] for q in items})
    assert "opening" in {q["kind"] for q in items}


def test_soundtrack_only_from_its_own_album() -> None:
    def x(album: str) -> dict:
        return {"collectionName": album, "previewUrl": "https://audio-ssl.itunes.apple.com/a.m4a"}

    good = ["Your Lie in April ORIGINAL SONG & SOUNDTRACK", "NARUTO ORIGINAL SOUNDTRACK 2",
            "Mushoku Tensei Jobless Reincarnation Season2 (Original Soundtrack 2)"]  # fmt: skip
    bad = ["Naruto Shippuden Original Soundtrack", "Your Lie In April Piano Collection",
           "Sweet Anime Song (Original Motion Picture Soundtrack), Vol. 4"]  # fmt: skip
    titles = ["Your Lie in April", "NARUTO", "Mushoku Tensei: Jobless Reincarnation"]
    got = reto.pick_tracks([x(a) for a in good + bad], titles)
    assert [t["album"] for t in got] == good


def test_streak_survives_today_and_breaks_after_a_gap(tmp_path) -> None:
    s = reto.Scores(tmp_path / "r.json")
    s.data["days"] = {"2026-12-20": 10, "2026-12-21": 12, "2026-12-22": 30}
    assert s.streak(date(2026, 12, 23)) == 3  # hoy aún no has jugado
    assert s.streak(date(2026, 12, 24)) == 0
    assert s.info(date(2026, 12, 23))["best_day"] == 30


async def test_day_api_keeps_the_same_questions(tmp_path, monkeypatch) -> None:
    from .test_main import _client

    g = _game(tmp_path, monkeypatch, n=20)

    async def game(request, rng, skip):  # noqa: ANN001, ANN202
        return reto.Game(None, g.st, g.p, rng, skip)

    monkeypatch.setattr(reto, "_game", game)
    sc = reto.Scores(tmp_path / "r.json")
    monkeypatch.setattr(reto, "scores", lambda _app: sc)
    with _client(monkeypatch) as c:
        c.headers.update({"host": "127.0.0.1:7000", "x-monfi-token": webapp.TOKEN})
        one = c.get("/api/reto/hoy").json()
        assert c.get("/api/reto/hoy").json()["items"] == one["items"]
        for i in range(10):
            info = c.post("/api/reto", json={"i": i, "stars": 9}).json()["info"]
        assert info["done"] and info["streak"] == 1 and info["best_day"] == 30
        c.post("/api/reto", json={"i": 0, "stars": 3})  # ya está: no cuenta dos veces
        assert len(c.get("/api/reto").json()["answers"]) == 10
        assert c.post("/api/reto", json={"kind": "ost", "score": 4}).json()["best"] == 4
        assert c.post("/api/reto", json={"kind": "ost", "score": 7}).json()["record"] is True
        assert c.post("/api/reto", json={"kind": "nada", "score": 7}).status_code == 400


def test_summary_adds_up() -> None:
    media = {i: _anime(i) for i in range(1, 9)}
    p = _profile([_entry(i, score=10 if i == 3 else 6) for i in range(1, 9)], media)
    entries = [_entry(i, score=10 if i == 3 else 6) for i in range(1, 9)]
    entries.append({"id": "99", "title": "Peli", "eps": {"0": {"done": True}}})
    r = resumen.build(entries, p)
    assert (r["animes"], r["episodes"], r["films"]) == (9, 96, 1)
    assert r["minutes"] == 96 * 24 + 100 and r["top"][0]["anilist"] == 3
    assert r["mean"] == 6.5 and sum(r["spread"]) == 8 and r["spread"][9] == 1
    assert r["love"]["anilist"] == 3 and r["oldest"]["year"] == 2001
    assert resumen.build([], _profile([], {}))["animes"] == 0


def test_slim_keeps_a_few_scenes() -> None:
    m = {"streamingEpisodes": [{"title": f"Episode {i} - x", "thumbnail":
                                f"https://img1.ak.crunchyroll.com/{i}.jpg"} for i in range(1, 221)]
         + [{"title": "x", "thumbnail": "https://malo.example/x.jpg"}]}  # fmt: skip
    s = foryou.slim(SimpleNamespace(**m).__dict__)["scenes"]
    assert 10 <= len(s) <= 14 and s[0]["ep"] == 1 and all("crunchyroll" in x["url"] for x in s)
