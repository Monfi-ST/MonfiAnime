""" "Para ti": un feed sin fin hecho con lo que has visto (openings, voces, recomendaciones…).

- AniList: reparto, recomendaciones con votos, secuelas y tráiler (en disco, 7 días).
- Openings y endings: vídeos de animethemes.moe. Su API falla a ratos (503), así que el índice
  sale de la copia diaria de github.com/ToshY/animethemes-moe-tracker. No se guarda ningún vídeo.
Nada de spoilers: fuera los temas marcados como tal y los de episodios que no has visto.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config
from app.info import _known_ids, _query, _rel_card, norm
from app.names import romaji, shown, with_en
from app.watch import eps_of, summary
from app.watchlist import watchlist

log = logging.getLogger("monfianime.foryou")
router = APIRouter()
THEMES = "https://toshy.github.io/animethemes-moe-tracker"
MIN_SEEN = 5
SERIES = ("TV", "TV_SHORT", "ONA", "MOVIE")
BATCH = 8
WEEK = 7 * 86400
REPEAT_S = 14 * 86400  # lo que ya te ha salido no vuelve en dos semanas (salvo que se acabe)
MAX_QUERIES = 10  # AniList: 30 por minuto entre toda la app
PATTERN = ["theme", "voice", "soon", "rec", "guess", "sequel", "theme", "rec", "voice", "new",
           "guess"]  # fmt: skip
COMING = ("NOT_YET_RELEASED", "RELEASING")

SEEN_QUERY = """query ($ids: [Int]) { Page(perPage: 25) { media(id_in: $ids, type: ANIME) {
  id idMal title { romaji english } genres format coverImage { extraLarge large } bannerImage
  seasonYear episodes duration averageScore
  studios(isMain: true) { nodes { name } } streamingEpisodes { title thumbnail }
  characters(sort: [ROLE, FAVOURITES_DESC], perPage: 8) { edges { role
    node { id name { full } gender image { large } }
    voiceActors(language: JAPANESE, sort: [RELEVANCE]) { id name { full } image { large } } } }
  recommendations(sort: RATING_DESC, perPage: 8) { nodes { rating
    mediaRecommendation { id type isAdult format status } } }
  relations { edges { relationType(version: 2) node { id type format } } } } } }"""
NEW_QUERY = """query ($ids: [Int]) { Page(perPage: 25) { media(id_in: $ids, type: ANIME) {
  id title { romaji english } genres format status episodes seasonYear averageScore isAdult
  startDate { year month day } coverImage { extraLarge large } bannerImage
  trailer { id site } nextAiringEpisode { episode airingAt }
  relations { edges { relationType(version: 2) node { id type } } } } } }"""


def _load(path: Path) -> dict:
    try:
        d = json.loads(path.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        tmp.replace(path)
    except OSError as e:
        log.info("No pude guardar %s: %s", path.name, e)


class Store:
    """Ficheros del apartado (data/foryou/)."""

    def __init__(self, folder: Path | None = None) -> None:
        self.dir = folder or config.DATA_DIR / "foryou"
        self.media: dict[str, dict] = _load(self.dir / "media.json")
        self.new: dict[str, dict] = _load(self.dir / "new.json")
        self.themes: dict[str, dict] = _load(self.dir / "themes.json")
        self.index: dict = _load(self.dir / "index.json")
        self.mine: dict = {"hidden": {}, "shown": {}} | _load(self.dir / "mine.json")
        self.lock = asyncio.Lock()

    def save(self, name: str, data: dict) -> None:
        _save(self.dir / f"{name}.json", data)


def store(app_) -> Store:  # noqa: ANN001
    if not hasattr(app_.state, "foryou"):
        app_.state.foryou = Store()
    return app_.state.foryou


def slim(m: dict) -> dict:
    """Escenas sueltas de los episodios (para los minijuegos), sin guardar cientos."""
    eps = []
    for s in m.pop("streamingEpisodes", None) or []:
        n = re.match(r"Episode (\d+)\b", s.get("title") or "")
        url = str(s.get("thumbnail") or "")
        if re.match(r"https://[\w.-]+\.crunchyroll\.com/", url):
            eps.append({"ep": int(n[1]) if n else 1, "url": url})
    m["scenes"] = eps[:: max(1, len(eps) // 12)][:14]
    return m


# --- datos ------------------------------------------------------------------------------------


async def _media(client, st: Store, name: str, query: str, ids: list[int]) -> dict[int, dict]:  # noqa: ANN001
    """Fichas de AniList por id; solo pide lo que falta o ha caducado."""
    table = getattr(st, name)
    now = time.time()
    todo = [
        i for i in ids
        if now - (hit := table.get(str(i), {})).get("at", 0) > WEEK
        or (name == "media" and "scenes" not in hit["m"])  # guardado antes de los minijuegos
    ]  # fmt: skip
    for n in range(0, min(len(todo), 25 * MAX_QUERIES), 25):
        try:
            data = await _query(client, query, {"ids": todo[n : n + 25]})
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            log.info("Para ti: AniList no responde: %s", e)
            break
        for m in data["Page"]["media"]:
            table[str(m["id"])] = {"at": now, "m": slim(m) if name == "media" else m}
    if todo:
        st.save(name, table)
    return {i: table[str(i)]["m"] for i in ids if str(i) in table}


async def _themes(client, st: Store, mal: int | None) -> list[dict]:  # noqa: ANN001
    """Openings y endings de un anime (por su id de MyAnimeList)."""
    if not mal:
        return []
    now = time.time()
    hit = st.themes.get(str(mal))
    if hit and now - hit["at"] < 4 * WEEK:
        return hit["t"]
    try:
        if now - st.index.get("at", 0) > WEEK:
            r = await client.get(f"{THEMES}/manifest.json", timeout=30)
            r.raise_for_status()
            st.index = {
                "at": now,
                "ids": {str(x["malID"]): x["id"] for x in r.json() if x["malID"]},
            }
            st.save("index", st.index)
        aid = st.index["ids"].get(str(mal))
        out: list[dict] = []
        if aid:
            r = await client.get(f"{THEMES}/{aid}.json", timeout=15)
            r.raise_for_status()
            out = themes_from(r.json())
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
        log.info("Para ti: índice de openings: %s", e)
        return hit["t"] if hit else []
    st.themes[str(mal)] = {"at": now, "t": out}
    st.save("themes", st.themes)
    return out


def themes_from(anime: dict) -> list[dict]:
    out = []
    for t in anime.get("animethemes") or []:
        for e in t.get("animethemeentries") or []:
            videos = (e.get("videos") or {}).get("nodes") or []
            if e.get("spoiler") or e.get("nsfw") or not videos or t.get("type") not in ("OP", "ED"):
                continue
            good = [v for v in videos if (v.get("resolution") or 0) >= 720] or videos
            # Sin créditos ni letra encima y, a igualdad, el que menos pesa.
            v = min(good, key=lambda v: (not v.get("nc"), bool(v.get("lyrics") or v.get("subbed")),
                                         v.get("size") or 0))  # fmt: skip
            if not str(v.get("link", "")).startswith("https://v.animethemes.moe/"):
                continue
            song = t.get("song") or {}
            artists = [
                ((p.get("artist") or {}).get("name") or {}).get("main")
                for p in song.get("performances") or []
            ]
            out.append({
                "slug": t.get("slug") or t["type"], "type": t["type"],
                "song": (song.get("title") or {}).get("romaji") or "",
                "artist": ", ".join(dict.fromkeys(a for a in artists if a)),
                "from": int(m[0]) if (m := re.match(r"\d+", e.get("episodes") or "")) else 1,
                "video": v["link"],
            })  # fmt: skip
            break  # una versión de cada tema
    return out


# --- qué se puede contar con lo visto ---------------------------------------------------------


class Profile:
    """Lo que has visto cruzado con AniList."""

    def __init__(self, entries: list[dict], ids: dict[str, int], media: dict[int, dict]) -> None:
        self.seen: dict[int, dict] = {}  # AniList → {kitsu, score, upto, complete}
        for e in entries:
            if (a := ids.get(e["id"])) is None:
                continue
            s = summary(e)
            done = [n for n, v in eps_of(e).items() if v.get("done")]
            self.seen[a] = {"kitsu": e["id"], "score": e.get("score"), "poster": e.get("poster"),
                            "complete": s["complete"], "upto": max(done, default=0)}  # fmt: skip
        self.media = {a: m for a, m in media.items() if a in self.seen}
        self._parent: dict[int, int] = {}
        for a, m in self.media.items():
            for e in (m.get("relations") or {}).get("edges") or []:
                n = e.get("node") or {}
                if n.get("type") == "ANIME" and e.get("relationType") not in ("CHARACTER", "OTHER"):
                    self._parent[self.saga(n["id"])] = self.saga(a)

    def saga(self, a: int) -> int:
        """Las temporadas y películas de una misma historia comparten saga."""
        while (p := self._parent.setdefault(a, a)) != a:
            a = p
        return a

    def weight(self, a: int) -> float:
        """Cuánto pesa un anime según tu nota: un 6 o menos casi nada, sin nota lo normal."""
        s = self.seen[a]["score"]
        return 1.0 if s is None else max(0.05, min(2.0, (s - 6) / 1.7))

    def genres(self) -> Counter:
        c: Counter = Counter()
        for a, m in self.media.items():
            for g in m.get("genres") or []:
                c[g] += self.weight(a)
        return c

    def card(self, a: int) -> dict:
        m, s = self.media[a], self.seen[a]
        t = m.get("title") or {}
        return with_en({"anilist": a, "id": s["kitsu"],
                "title": t.get("romaji") or t.get("english") or "",
                "title_en": t.get("english") or "", "score": s["score"],
                "poster": (m.get("coverImage") or {}).get("large") or s["poster"] or "",
                "banner": m.get("bannerImage") or ""})  # fmt: skip

    def voices(self) -> list[dict]:
        """Actores que has oído en dos o más historias distintas."""
        roles: dict[int, dict] = {}
        for a, m in self.media.items():
            for e in (m.get("characters") or {}).get("edges") or []:
                va, ch = next(iter(e.get("voiceActors") or []), None), e.get("node")
                if not va or not ch or not (ch.get("image") or {}).get("large"):
                    continue
                v = roles.setdefault(va["id"], {"va": va, "by": {}})
                key = self.saga(a)
                w = self.weight(a) + (1 if e.get("role") == "MAIN" else 0)
                if key not in v["by"] or v["by"][key][0] < w:
                    v["by"][key] = (w, a, ch)
        out = []
        for v in roles.values():
            if len(v["by"]) < 2:
                continue
            best = sorted(v["by"].values(), key=lambda x: -x[0])
            out.append({"id": v["va"]["id"], "name": v["va"]["name"]["full"], "total": len(best),
                        "image": (v["va"].get("image") or {}).get("large") or "",
                        "roles": [(a, ch) for _, a, ch in best[:6]]})  # fmt: skip
        return out

    def recommended(self) -> list[tuple[float, int, int]]:
        """(peso, anime no visto, por cuál de los tuyos), de más a menos recomendado."""
        total: dict[int, float] = defaultdict(float)
        why: dict[int, tuple[float, int]] = {}
        for a, m in self.media.items():
            for n in (m.get("recommendations") or {}).get("nodes") or []:
                r, votes = n.get("mediaRecommendation") or {}, n.get("rating") or 0
                if (
                    votes < 5
                    or r.get("type") != "ANIME"
                    or r.get("isAdult")
                    or r.get("format") == "MUSIC"
                    or r["id"] in self.seen
                ):
                    continue
                w = math.log2(1 + votes) * self.weight(a)
                total[r["id"]] += w
                if w > why.get(r["id"], (0, 0))[0]:
                    why[r["id"]] = (w, a)
        return sorted(((w, i, why[i][1]) for i, w in total.items() if i in why), reverse=True)

    def sequels(self) -> list[tuple[int, int]]:
        """(continuación que no has visto, la tuya que va justo antes)."""
        out = {}
        for a, m in self.media.items():
            if not self.seen[a]["complete"]:
                continue
            for e in (m.get("relations") or {}).get("edges") or []:
                n = e.get("node") or {}
                if (
                    e.get("relationType") == "SEQUEL"
                    and n.get("type") == "ANIME"
                    and n.get("format") in ("TV", "TV_SHORT", "ONA", "OVA", "MOVIE", None)
                    and n["id"] not in self.seen
                ):
                    out[n["id"]] = a
        return list(out.items())


def _reel(m: dict) -> dict:
    """Ficha de un anime que no has visto."""
    cover, tr = m.get("coverImage") or {}, m.get("trailer") or {}
    return _rel_card(m) | {
        "poster": cover.get("extraLarge") or cover.get("large") or "",
        "banner": m.get("bannerImage") or "",
        "genres": (m.get("genres") or [])[:4],
        "score": m.get("averageScore"),
        "start": m.get("startDate") or {},
        "next": m.get("nextAiringEpisode"),
        "trailer": tr["id"] if tr.get("site") == "youtube" and tr.get("id") else None,
    }


class Feed:
    """Reparte tipos de reel sin repetir y sin dos seguidos del mismo anime."""

    def __init__(self, client, st: Store, prof: Profile, season: list[int], skip: set[str]) -> None:  # noqa: ANN001
        self.client, self.st, self.p = client, st, prof
        self.season = season
        now = time.time()
        shown = {k for k, t in st.mine["shown"].items() if now - t < REPEAT_S}
        self.skip, self.shown = set(skip), shown
        self.hidden = {int(k) for k in st.mine["hidden"]}
        self.recent: list[int] = []
        self.rng = random.Random()

    def fresh(self, key: str, old: bool) -> bool:
        return key not in self.skip and (old or key not in self.shown)

    def pick(self, items: list, weights: list[float]):  # noqa: ANN201
        return self.rng.choices(items, weights)[0] if items else None

    async def details(self, ids: list[int]) -> dict[int, dict]:
        return await _media(self.client, self.st, "new", NEW_QUERY, ids)

    async def theme(self, old: bool, kind: str = "theme") -> dict | None:
        pool = [a for a in self.p.media if a not in self.recent and a not in self.hidden]
        for _ in range(12):
            a = self.pick(pool, [0.3 + self.p.weight(a) for a in pool])
            if a is None:
                return None
            pool.remove(a)
            s = self.p.seen[a]
            ts = [
                t
                for t in await _themes(self.client, self.st, self.p.media[a].get("idMal"))
                if (s["complete"] or t["from"] <= max(1, s["upto"]))
                and self.fresh(f"{kind}:{t['video']}", old)
            ]
            if not ts:
                continue
            t = self.rng.choice(ts)
            reel = {"kind": kind, "key": f"{kind}:{t['video']}", "anime": self.p.card(a)} | t
            if kind == "guess":
                others = {}
                for b in self.p.media:
                    if self.p.saga(b) != self.p.saga(a):
                        others.setdefault(self.p.saga(b), []).append(b)
                if len(others) < 3:
                    return None
                wrong = [self.rng.choice(x) for x in self.rng.sample(list(others.values()), 3)]
                cards = [reel["anime"], *map(self.p.card, wrong)]
                names = [{"text": shown(c), "sub": romaji(c)} for c in cards]
                self.rng.shuffle(names)
                reel["options"] = names
                reel["right"] = names.index(
                    {"text": shown(reel["anime"]), "sub": romaji(reel["anime"])}
                )
            self.recent.append(a)
            return reel
        return None

    async def guess(self, old: bool) -> dict | None:
        return await self.theme(old, "guess")

    async def voice(self, old: bool) -> dict | None:
        vs = [v for v in self.p.voices() if self.fresh(f"voice:{v['id']}", old)]
        v = self.pick(vs, [v["total"] ** 2 for v in vs])
        if not v:
            return None
        roles = [
            {
                "character": ch["name"]["full"],
                "image": ch["image"]["large"],
                "anime": self.p.card(a),
            }
            for a, ch in v["roles"]
        ]
        return {"kind": "voice", "key": f"voice:{v['id']}", "id": v["id"], "name": v["name"],
                "image": v["image"], "total": v["total"], "roles": roles}  # fmt: skip

    def _unseen(self, m: dict, own: bool = False) -> bool:
        """Se puede enseñar: no es adulto, no lo has quitado y, si es una segunda temporada,
        solo cuando has visto la anterior."""
        if m["id"] in self.p.seen or m["id"] in self.hidden or m.get("isAdult"):
            return False
        prev = [
            e["node"]["id"]
            for e in (m.get("relations") or {}).get("edges") or []
            if e.get("relationType") == "PREQUEL" and (e.get("node") or {}).get("type") == "ANIME"
        ]
        return own or not prev

    async def rec(self, old: bool) -> dict | None:
        top = [
            r for r in self.p.recommended()
            if r[1] not in self.hidden and self.fresh(f"rec:{r[1]}", old)
        ][:50]  # fmt: skip
        info = await self.details([i for _, i, _ in top])
        top = [r for r in top if r[1] in info and self._unseen(info[r[1]])]
        r = self.pick(top, [w**2 for w, _, _ in top])
        if not r:
            return None
        return {"kind": "rec", "key": f"rec:{r[1]}", "anime": _reel(info[r[1]]),
                "why": self.p.card(r[2])}  # fmt: skip

    async def coming(self) -> list[tuple[dict, int]]:
        """Temporadas nuevas (anunciadas o en emisión) de lo que has visto, con la tuya de la que
        vienen. Sigue la cadena aunque te falte alguna de en medio por marcar."""
        todo, known, out = self.p.sequels(), set(self.p.seen), []
        for _ in range(6):
            todo = [(n, a) for n, a in todo if n not in known]
            if not todo:
                break
            known |= {n for n, _ in todo}
            info = await self.details([n for n, _ in todo])
            nxt = {}
            for n, a in todo:
                m = info.get(n)
                if not m or m.get("isAdult"):
                    continue
                if m.get("status") in COMING and m.get("format") in (*SERIES, None):
                    out.append((m, a))
                for e in (m.get("relations") or {}).get("edges") or []:
                    if e.get("relationType") == "SEQUEL" and e["node"].get("type") == "ANIME":
                        nxt[e["node"]["id"]] = a
            todo = list(nxt.items())
        return [(m, a) for m, a in out if m["id"] not in self.hidden]

    async def soon(self, old: bool) -> dict | None:
        pool = [(m, a) for m, a in await self.coming() if self.fresh(f"soon:{m['id']}", old)]
        x = self.pick(pool, [self.p.weight(a) for _, a in pool])
        if not x:
            return None
        return {"kind": "soon", "key": f"soon:{x[0]['id']}", "anime": _reel(x[0]),
                "why": self.p.card(x[1])}  # fmt: skip

    async def sequel(self, old: bool) -> dict | None:
        pairs = [
            (n, a) for n, a in self.p.sequels()
            if n not in self.hidden and self.fresh(f"sequel:{n}", old)
        ]  # fmt: skip
        info = await self.details([n for n, _ in pairs])
        pairs = [
            (n, a) for n, a in pairs
            if n in info and self._unseen(info[n], own=True) and info[n].get("status") not in COMING
        ]  # fmt: skip
        x = self.pick(pairs, [self.p.weight(a) for _, a in pairs])
        if not x:
            return None
        return {"kind": "sequel", "key": f"sequel:{x[0]}", "anime": _reel(info[x[0]]),
                "why": self.p.card(x[1])}  # fmt: skip

    async def new(self, old: bool) -> dict | None:
        info = await self.details([i for i in self.season if i not in self.p.seen])
        likes = self.p.genres()
        top = max(likes.values(), default=1)
        pool = [
            m for i, m in info.items() if self._unseen(m) and self.fresh(f"new:{i}", old)
        ]  # fmt: skip
        fit = [
            sum(likes[g] / top for g in m.get("genres") or []) / max(1, len(m.get("genres") or []))
            for m in pool
        ]
        m = self.pick(pool, [0.01 + f**2 for f in fit])
        if not m:
            return None
        mine = [g for g, _ in likes.most_common(6) if g in (m.get("genres") or [])]
        return {"kind": "new", "key": f"new:{m['id']}", "anime": _reel(m), "genres": mine[:2]}

    async def take(self, n: int) -> list[dict]:
        out: list[dict] = []
        # Empieza por un opening: entrar y que suene algo tuyo.
        at = 0 if not self.skip else self.rng.randrange(len(PATTERN))
        for old in (False, True):  # si se acaba lo nuevo, vuelve a salir lo de hace días
            misses = 0
            while len(out) < n and misses < len(PATTERN):
                kind = PATTERN[at % len(PATTERN)]
                at += 1
                self.recent = self.recent[-4:]
                r = await getattr(self, kind)(old)
                if r is None:
                    misses += 1
                    continue
                misses = 0
                self.skip.add(r["key"])
                if r["kind"] not in ("theme", "guess", "voice"):
                    self.skip |= {
                        f"{k}:{r['anime']['anilist']}" for k in ("rec", "sequel", "new", "soon")
                    }
                out.append(r)
            if len(out) >= n:
                break
        return out


# --- API --------------------------------------------------------------------------------------


async def _season(request: Request) -> list[int]:
    from app.discover import discover

    try:
        d = json.loads((await discover(request)).body)
        return [
            x["anilist"] for s in d["sections"] if s["key"] in ("season", "trending")
            for x in s["items"]
        ]  # fmt: skip
    except (httpx.HTTPError, KeyError, ValueError):
        return []


def _entries(app_) -> list[dict]:  # noqa: ANN001
    from app.webapp import state

    state(app_)
    return [
        e for e in app_.state.history.load().values()
        if e.get("id") and any(v.get("done") for v in eps_of(e).values())
    ]  # fmt: skip


async def _profile(client, st: Store, entries: list[dict]) -> Profile | None:  # noqa: ANN001
    ids = await _known_ids(client, {e["id"]: None for e in entries})
    # Si hay más de los que caben en una tanda de AniList, primero los que más te gustan.
    entries.sort(key=lambda e: (-(e.get("score") or 7), -e.get("ts", 0)))
    order = [ids[e["id"]] for e in entries if e["id"] in ids]
    media = await _media(client, st, "media", SEEN_QUERY, order)
    return Profile(entries, ids, media) if media else None


@router.get("/api/foryou/soon")
async def api_soon(request: Request) -> dict:
    """ "Vuelven tus series": lo que está en emisión y lo anunciado, por fecha de estreno."""
    entries = _entries(request.app)
    client: httpx.AsyncClient = request.app.state.http
    st = store(request.app)
    if not entries:
        return {"items": []}
    async with st.lock:
        prof = await _profile(client, st, entries)
        if prof is None:
            return {"items": [], "error": "AniList no responde ahora mismo"}
        found = await Feed(client, st, prof, [], set()).coming()

    def when(m: dict) -> tuple:
        d = m.get("startDate") or {}
        known = (d.get("year") or 9999, d.get("month") or 13, d.get("day") or 32)
        return (m["status"] != "RELEASING", *known)

    found.sort(key=lambda x: when(x[0]))
    return {"items": [_reel(m) | {"of": shown(prof.card(a))} for m, a in found]}


@router.get("/api/foryou")
async def api_foryou(request: Request, skip: str = "") -> dict:
    entries = _entries(request.app)
    if len(entries) < MIN_SEEN:
        return {"items": [], "have": len(entries), "need": MIN_SEEN}
    client: httpx.AsyncClient = request.app.state.http
    st = store(request.app)
    async with st.lock:
        prof = await _profile(client, st, entries)
        if prof is None:
            return {"items": [], "error": "AniList no responde ahora mismo"}
        feed = Feed(client, st, prof, await _season(request), set(skip.split("|")) - {""})
        items = await feed.take(BATCH)
    todo = {norm(e.get("title") or "") for e in watchlist(request.app).items()}
    for r in items:
        if r["kind"] in ("rec", "sequel", "new", "soon"):
            r["pending"] = norm(r["anime"]["title"]) in todo
    return {"items": items}


@router.post("/api/foryou")
async def api_foryou_mark(request: Request) -> JSONResponse:
    """{action: shown, key} | {action: hide, anilist}: lo que ya ha salido y lo que no interesa."""
    from app.webapp import _deny, _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    body = await _json(request)
    st, now = store(request.app), time.time()
    if body.get("action") == "shown" and body.get("key"):
        shown = {k: t for k, t in st.mine["shown"].items() if now - t < REPEAT_S}
        st.mine["shown"] = shown | {str(body["key"])[:200]: now}
    elif body.get("action") == "hide" and str(body.get("anilist", "")).isdigit():
        st.mine["hidden"][str(body["anilist"])] = now
    else:
        return JSONResponse({"error": "acción desconocida"}, status_code=400)
    st.save("mine", st.mine)
    return JSONResponse({"ok": True})
