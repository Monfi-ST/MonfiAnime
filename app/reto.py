"""Reto del día y minijuegos, hechos solo con lo que has visto.

Diez preguntas al día (las mismas todo el día), con racha; y cada minijuego suelto, con récord.
Cada pregunta vale 3 estrellas; las pistas o tardar en lo borroso las bajan. De dónde sale:
openings y endings de AnimeThemes, bandas sonoras de las muestras de 30 s de Apple Music, y
carátulas, escenas, personajes, voces, años y estudios de AniList. Sin spoilers: ni temas ni
escenas de episodios que no has visto.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import config, foryou
from app.files import load_json, save_json
from app.names import romaji, shown

log = logging.getLogger("monfianime.reto")
router = APIRouter()
PER_DAY = 10
SPARES = 3  # por si algún vídeo o imagen no carga
MIN_SAGAS = 6
STARS = 3
KINDS = ("opening", "ending", "mudo", "ost", "escena", "portada", "zoom", "personaje", "intruso",
         "voz", "antes", "estudio", "artista", "pistas", "parejas", "nota")  # fmt: skip
QUIET = ("antes", "estudio", "intruso", "nota", "pistas", "parejas")  # sin vídeo ni audio
GENRES = {"Action": "acción", "Adventure": "aventura", "Comedy": "comedia", "Drama": "drama",
          "Ecchi": "ecchi", "Fantasy": "fantasía", "Horror": "terror",
          "Mahou Shoujo": "chicas mágicas", "Mecha": "mecha", "Music": "música",
          "Mystery": "misterio", "Psychological": "psicológico", "Romance": "romance",
          "Sci-Fi": "ciencia ficción", "Slice of Life": "recuentos de la vida",
          "Sports": "deportes", "Supernatural": "sobrenatural",
          "Thriller": "thriller"}  # fmt: skip


def words(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").lower()
    return " ".join(re.findall(r"[a-z0-9]+", s))


def pick_tracks(results: list[dict], titles: list[str]) -> list[dict]:
    """Solo discos que se llaman como el anime y son su banda sonora: en Apple Music abundan
    las versiones de piano y los recopilatorios de otros."""
    out, names = [], [w for t in titles if len(w := words(t)) >= 4]
    for x in results:
        album = words(x.get("collectionName") or "")
        url = str(x.get("previewUrl") or "")
        if "soundtrack" not in album or not re.match(r"https://[\w.-]+\.apple\.com/", url):
            continue
        name = next((n for n in names if album == n or album.startswith(n + " ")), None)
        # "Naruto Shippuden Original Soundtrack" no es de "Naruto".
        rest = album[len(name) :] if name else ""
        extra = re.sub(r"\b(original|soundtracks?|songs?|season\s?\d*|vol|volume|music|the|and|tv|"
                       r"animation|anime|series|collection|ost|\d+)\b", "", rest)  # fmt: skip
        if name and not extra.strip():
            out.append({"url": url, "album": x["collectionName"], "track": x.get("trackName") or "",
                        "artist": x.get("artistName") or ""})  # fmt: skip
    return out


class Game:
    """Hace preguntas de cada tipo. Cada una devuelve None si con lo visto no se puede."""

    def __init__(self, client, st, prof, rng: random.Random, skip: set[str] = frozenset()) -> None:  # noqa: ANN001
        self.client, self.st, self.p, self.rng = client, st, prof, rng
        self.used: set[int] = set()  # sagas que ya han salido
        self.skip = set(skip)
        self.sagas: dict[int, list[int]] = {}
        for a in prof.media:
            self.sagas.setdefault(prof.saga(a), []).append(a)

    # --- ayudas ---

    def animes(self, ok=lambda m: True) -> list[int]:  # noqa: ANN001
        """Los que valen, en orden al azar (los que mejor nota tienen salen más) y sin repetir."""
        pool = [a for a, m in self.p.media.items() if self.p.saga(a) not in self.used and ok(m)]
        return sorted(pool, key=lambda a: -(self.rng.random() ** (1 / (0.4 + self.p.weight(a)))))

    def others(self, a: int, n: int, ok=lambda m: True) -> list[int]:  # noqa: ANN001
        """n animes de otras historias, mejor si se parecen (género, época): que cueste."""
        mine = set(self.p.media[a].get("genres") or [])
        year = self.p.media[a].get("seasonYear") or 0
        cands = []
        for saga, members in self.sagas.items():
            good = [b for b in members if ok(self.p.media[b])]
            if saga == self.p.saga(a) or not good:
                continue
            b = self.rng.choice(good)
            m = self.p.media[b]
            near = len(mine & set(m.get("genres") or []))
            near += abs((m.get("seasonYear") or 0) - year) <= 4
            cands.append((near + self.rng.random() * 4, b))
        return [b for _, b in sorted(cands, reverse=True)[:n]]

    def title(self, a: int) -> str:
        return shown(self.p.card(a))

    def named(self, a: int) -> dict:
        """El inglés y, debajo, el japonés."""
        c = self.p.card(a)
        return {"text": shown(c), "sub": romaji(c)}

    def poster(self, a: int) -> str:
        c = self.p.media[a].get("coverImage") or {}
        return c.get("extraLarge") or c.get("large") or ""

    def cast(self, a: int) -> list[dict]:
        out = []
        for e in (self.p.media[a].get("characters") or {}).get("edges") or []:
            ch = e.get("node") or {}
            pic = (ch.get("image") or {}).get("large") or ""
            if pic and "default" not in pic and (ch.get("name") or {}).get("full"):
                va = next(iter(e.get("voiceActors") or []), None) or {}
                out.append({"id": ch["id"], "name": ch["name"]["full"], "image": pic,
                            "main": e.get("role") == "MAIN", "gender": ch.get("gender"),
                            "va": va.get("id"),
                            "va_name": (va.get("name") or {}).get("full") or ""})  # fmt: skip
        return out

    def ask(self, kind: str, key: str, a: int, q: str, media: dict, options: list[dict],
            right: int, note: str = "") -> dict | None:  # fmt: skip
        """`options[right]` es la buena; aquí se barajan. Textos repetidos = no vale."""
        texts = [o.get("text") or o.get("image") for o in options]
        if len(set(texts)) != len(texts) or f"{kind}:{key}" in self.skip:
            return None
        order = list(range(len(options)))
        self.rng.shuffle(order)
        self.used.add(self.p.saga(a))
        self.skip.add(f"{kind}:{key}")
        return {"kind": kind, "key": f"{kind}:{key}", "q": q, "media": media,
                "options": [options[i] for i in order], "right": order.index(right),
                "anime": self.p.card(a), "note": note}  # fmt: skip

    def which(
        self, kind: str, key: str, a: int, q: str, media: dict, note: str = ""
    ) -> dict | None:
        wrong = self.others(a, 3)
        if len(wrong) < 3:
            return None
        opts = [self.named(x) for x in (a, *wrong)]
        return self.ask(kind, key, a, q, media, opts, 0, note)

    # --- con música ---

    async def _theme(self, kind: str, type_: str | None, need_artist: bool = False):  # noqa: ANN202
        tries = 0
        for a in self.animes(lambda m: m.get("idMal")):
            if tries == 10:
                return None
            tries += 1
            s = self.p.seen[a]
            ts = [
                t for t in await foryou._themes(self.client, self.st, self.p.media[a]["idMal"])
                if (s["complete"] or t["from"] <= max(1, s["upto"]))
                and (type_ is None or t["type"] == type_)
                and (not need_artist or t["artist"])
                and f"{kind}:{t['video']}" not in self.skip
            ]  # fmt: skip
            if ts:
                return a, self.rng.choice(ts)
        return None

    @staticmethod
    def _song(t: dict) -> str:
        return " · ".join(x for x in (t["song"], t["artist"]) if x)

    async def opening(self, type_: str = "OP") -> dict | None:
        kind, name = ("opening", "opening") if type_ == "OP" else ("ending", "ending")
        if not (hit := await self._theme(kind, type_)):
            return None
        a, t = hit
        return self.which(kind, t["video"], a, f"¿De qué anime es este {name}?",
                          {"type": "theme", "url": t["video"]}, self._song(t))  # fmt: skip

    async def ending(self) -> dict | None:
        return await self.opening("ED")

    async def mudo(self) -> dict | None:
        if not (hit := await self._theme("mudo", "OP")):
            return None
        a, t = hit
        return self.which("mudo", t["video"], a, "Sin sonido y borroso: ¿qué opening es?",
                          {"type": "mute", "url": t["video"]}, self._song(t))  # fmt: skip

    async def artista(self) -> dict | None:
        if not (hit := await self._theme("artista", None, need_artist=True)):
            return None
        a, t = hit
        names = {
            x["artist"] for th in self.st.themes.values() for x in th["t"]
            if x["artist"] and len(x["artist"]) < 48
        } - {t["artist"]}  # fmt: skip
        mine = set(re.split(r", ", t["artist"]))
        names = sorted(n for n in names if not mine & set(n.split(", ")))
        if len(names) < 3:
            return None
        opts = [{"text": n} for n in (t["artist"], *self.rng.sample(names, 3))]
        what = "opening" if t["type"] == "OP" else "ending"
        return self.ask("artista", t["video"], a, f"¿Quién canta este {what} de {self.title(a)}?",
                        {"type": "video", "url": t["video"]}, opts, 0, t["song"])  # fmt: skip

    async def ost(self) -> dict | None:
        pool = self.animes(lambda m: m.get("format") != "MUSIC")
        cache = self.st.__dict__.setdefault("ost", foryou._load(self.st.dir / "ost.json"))
        known = [a for a in pool if (cache.get(str(a)) or {}).get("t")]
        # Se miran unos cuantos nuevos cada vez (Apple Music deja ~20 consultas por minuto).
        new = [a for a in pool if str(a) not in cache][: 4 if len(known) < 12 else 1]
        await asyncio.gather(*(self._tracks(a) for a in new))
        good = [a for a in pool if (cache.get(str(a)) or {}).get("t") or a in new]
        for a in good:
            if not (tracks := await self._tracks(a)):
                continue
            t = self.rng.choice(tracks)
            q = self.which("ost", t["url"], a, "Banda sonora: ¿de qué anime es?",
                           {"type": "audio", "url": t["url"], "from": "Apple Music"},
                           f"{t['track']} · {t['artist']}")  # fmt: skip
            if q:
                return q
        return None

    async def _tracks(self, a: int) -> list[dict]:
        cache = self.st.__dict__.setdefault("ost", foryou._load(self.st.dir / "ost.json"))
        now = time.time()
        if (hit := cache.get(str(a))) and now - hit["at"] < 30 * 86400:
            return hit["t"]
        t = self.p.media[a].get("title") or {}
        titles = [x for x in (t.get("english"), t.get("romaji")) if x]
        found: list[dict] = []
        try:
            for title in dict.fromkeys(titles):
                r = await self.client.get(
                    "https://itunes.apple.com/search", timeout=8,
                    params={"media": "music", "entity": "song", "limit": 50,
                            "term": f"{title} original soundtrack"},
                )  # fmt: skip
                r.raise_for_status()
                if found := pick_tracks(r.json().get("results") or [], titles):
                    break
        except (httpx.HTTPError, ValueError, TypeError) as e:
            log.info("Banda sonora: Apple Music no contesta: %s", e)
            return []
        cache[str(a)] = {"at": now, "t": self.rng.sample(found, min(12, len(found)))}
        self.st.save("ost", cache)
        return cache[str(a)]["t"]

    # --- con imágenes ---

    async def escena(self) -> dict | None:
        for a in self.animes(lambda m: m.get("scenes")):
            s = self.p.seen[a]
            top = 10**6 if s["complete"] else s["upto"]
            pool = [x for x in self.p.media[a]["scenes"] if x["ep"] <= top]
            if pool:
                x = self.rng.choice(pool)
                return self.which("escena", x["url"], a, "¿De qué anime es esta escena?",
                                  {"type": "image", "url": x["url"]})  # fmt: skip
        return None

    async def _cover(self, kind: str, q: str, type_: str) -> dict | None:
        for a in self.animes(self._has_cover):
            if f"{kind}:{a}" not in self.skip:
                return self.which(
                    kind,
                    str(a),
                    a,
                    q,
                    {
                        "type": type_,
                        "url": self.poster(a),
                        "x": self.rng.randint(25, 75),
                        "y": self.rng.randint(20, 60),
                    },
                )
        return None

    @staticmethod
    def _has_cover(m: dict) -> bool:
        return bool((m.get("coverImage") or {}).get("large"))

    async def portada(self) -> dict | None:
        return await self._cover("portada", "¿Qué anime se esconde aquí?", "blur")

    async def zoom(self) -> dict | None:
        return await self._cover("zoom", "Un trocito de carátula: ¿de qué anime?", "zoom")

    async def personaje(self) -> dict | None:
        for a in self.animes()[:30]:
            cast = [c for c in self.cast(a) if f"personaje:{c['id']}" not in self.skip][:4]
            if not cast:
                continue
            c = self.rng.choice(cast)
            pool = [
                x for b in self.others(a, 12) for x in self.cast(b)[:4]
                if x["gender"] == c["gender"] and x["name"] != c["name"]
            ]  # fmt: skip
            if len(pool) >= 3:
                opts = [{"text": x["name"]} for x in (c, *self.rng.sample(pool, 3))]
                q = self.ask("personaje", str(c["id"]), a, "¿Quién es?",
                             {"type": "blur", "url": c["image"]}, opts, 0)  # fmt: skip
                if q:
                    return q
        return None

    async def intruso(self) -> dict | None:
        for a in self.animes()[:30]:
            cast = self.cast(a)
            ids = {c["id"] for b in self.sagas[self.p.saga(a)] for c in self.cast(b)}
            pool = [
                (b, x) for b in self.others(a, 8) for x in self.cast(b)[:5] if x["id"] not in ids
            ]  # fmt: skip
            if len(cast) < 3 or not pool:
                continue
            b, odd = self.rng.choice(pool)
            opts = [{"text": x["name"], "image": x["image"]}
                    for x in (odd, *self.rng.sample(cast, 3))]  # fmt: skip
            q = self.ask("intruso", f"{a}-{odd['id']}", a, f"¿Quién NO sale en {self.title(a)}?",
                         {"type": "none"}, opts, 0,
                         f"{odd['name']} es de {self.title(b)}")  # fmt: skip
            if q:
                return q
        return None

    async def voz(self) -> dict | None:
        everyone = [
            (a, c) for a in self.p.media for c in self.cast(a) if c["va"]
        ]  # fmt: skip
        vs = [
            v for v in self.p.voices()
            if f"voz:{v['id']}" not in self.skip
            and any(self.p.saga(a) not in self.used for a, _ in v["roles"])
        ]  # fmt: skip
        self.rng.shuffle(vs)
        for v in vs[:20]:
            (a, one), (b, two) = self.rng.sample(v["roles"], 2)
            pool = [
                (x, c) for x, c in everyone
                if c["va"] != v["id"] and self.p.saga(x) not in (self.p.saga(a), self.p.saga(b))
            ]  # fmt: skip
            if len(pool) < 3:
                return None
            opts = [{"text": two["name"]["full"], "image": two["image"]["large"],
                     "sub": self.title(b)}]  # fmt: skip
            opts += [{"text": c["name"], "image": c["image"], "sub": self.title(x)}
                     for x, c in self.rng.sample(pool, 3)]  # fmt: skip
            q = self.ask("voz", str(v["id"]), a,
                         f"¿Quién tiene la misma voz que {one['name']['full']}?",
                         {"type": "face", "url": one["image"]["large"], "text": self.title(a)},
                         opts, 0, f"Es la voz de {v['name']}")  # fmt: skip
            if q:
                return q
        return None

    # --- de saber ---

    async def antes(self) -> dict | None:
        for a in self.animes(lambda m: m.get("seasonYear"))[:20]:
            years = {self.p.media[a]["seasonYear"]}
            four = [a]
            for b in self.others(a, 40, lambda m: m.get("seasonYear")):
                if (y := self.p.media[b]["seasonYear"]) not in years:
                    years.add(y)
                    four.append(b)
                if len(four) == 4:
                    break
            if len(four) < 4:
                continue
            four.sort(key=lambda x: self.p.media[x]["seasonYear"])
            opts = [self.named(x) | {"image": self.poster(x),
                     "after": str(self.p.media[x]["seasonYear"])} for x in four]  # fmt: skip
            q = self.ask("antes", "-".join(map(str, four)), four[0], "¿Cuál se estrenó antes?",
                         {"type": "none"}, opts, 0)  # fmt: skip
            if q:
                return q
        return None

    def _studio(self, a: int) -> str:
        nodes = (self.p.media[a].get("studios") or {}).get("nodes") or []
        return nodes[0]["name"] if nodes else ""

    async def estudio(self) -> dict | None:
        names = sorted({s for a in self.p.media if (s := self._studio(a))})
        for a in self.animes():
            s = self._studio(a)
            every = {n["name"] for n in (self.p.media[a].get("studios") or {}).get("nodes") or []}
            wrong = [n for n in names if n not in every]
            if s and len(wrong) >= 3 and f"estudio:{a}" not in self.skip:
                opts = [{"text": n} for n in (s, *self.rng.sample(wrong, 3))]
                return self.ask(
                    "estudio",
                    str(a),
                    a,
                    f"¿Qué estudio hizo {self.title(a)}?",
                    {"type": "image", "url": self.poster(a), "tall": True},
                    opts,
                    0,
                )
        return None

    async def nota(self) -> dict | None:
        """Tus propias notas: ¿a cuál le pusiste más?"""
        rated = {a: s["score"] for a, s in self.p.seen.items()
                 if s["score"] is not None and a in self.p.media}  # fmt: skip
        for a in self.animes(lambda m: m["id"] in rated)[:30]:
            low = [b for b in self.others(a, 60, lambda m: m["id"] in rated)
                   if 0.4 <= rated[a] - rated[b] <= 3]  # fmt: skip
            if len(low) < 3:
                continue
            four = [a, *low[:3]]
            opts = [self.named(x) | {"image": self.poster(x),
                     "after": f"{rated[x]:g}".replace(".", ",")} for x in four]  # fmt: skip
            q = self.ask("nota", "-".join(map(str, four)), a, "¿A cuál le pusiste más nota?",
                         {"type": "none"}, opts, 0)  # fmt: skip
            if q:
                return q
        return None

    async def pistas(self) -> dict | None:
        for a in self.animes(lambda m: m.get("seasonYear")):
            m, cast = self.p.media[a], self.cast(a)
            if len(cast) < 4 or f"pistas:{a}" in self.skip:
                continue
            g = [GENRES.get(x, x.lower()) for x in (m.get("genres") or [])[:3]]
            size = (
                "Es una película"
                if m.get("format") == "MOVIE"
                else (f"Tiene {m['episodes']} episodios" if m.get("episodes") else "Es una serie")
            )
            clues = [f"{size} de {m['seasonYear']}, de {', '.join(g) or 'varios géneros'}",
                     f"La hizo {self._studio(a) or 'un estudio pequeño'} "
                     f"y sale {cast[-1]['name']}",
                     f"Alguien importante se llama {cast[0]['name']}"]  # fmt: skip
            return self.which("pistas", str(a), a, "¿De qué anime hablo?",
                              {"type": "clues", "clues": clues})  # fmt: skip
        return None

    async def parejas(self) -> dict | None:
        four: list[tuple[int, dict]] = []
        for a in self.animes(self._has_cover):
            if self.p.saga(a) in {self.p.saga(x) for x, _ in four}:
                continue
            mains = [c for c in self.cast(a) if c["main"]]
            if mains and all(c["name"] != mains[0]["name"] for _, c in four):
                four.append((a, self.rng.choice(mains[:2])))
            if len(four) == 4:
                break
        if len(four) < 4 or (key := "-".join(str(c["id"]) for _, c in four)) in self.skip:
            return None
        self.used |= {self.p.saga(a) for a, _ in four}
        right = list(range(4))
        self.rng.shuffle(right)
        return {"kind": "parejas", "key": f"parejas:{key}", "q": "Une cada personaje con su anime",
                "media": {"type": "pairs"},
                "left": [{"text": c["name"], "image": c["image"]} for _, c in four],
                "options": [self.named(four[i][0]) | {"image": self.poster(four[i][0])}
                            for i in right],
                "pairs": [right.index(i) for i in range(4)],
                "right": -1, "anime": self.p.card(four[0][0]), "note": ""}  # fmt: skip

    # --- tandas ---

    async def one(self, kind: str) -> dict | None:
        try:
            return await getattr(self, kind)()
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as e:
            log.warning("Minijuego %s: %s: %s", kind, type(e).__name__, e)
            return None

    async def fill(self, kinds: list[str], n: int) -> list[dict]:
        out: list[dict] = []
        misses = 0
        i = 0
        while len(out) < n and misses < 2 * len(kinds):
            q = await self.one(kinds[i % len(kinds)])
            i += 1
            misses = 0 if q else misses + 1
            if q:
                out.append(q)
            elif misses == len(kinds):
                self.used.clear()  # pocos animes: pueden repetirse
        return out


# --- lo guardado ------------------------------------------------------------------------------


class Scores:
    """data/reto.json: el reto de hoy, los resultados de cada día y los récords."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or config.DATA_DIR / "reto.json"
        self.data = {"today": {}, "days": {}, "best": {}} | load_json(self.path)

    def save(self) -> None:
        save_json(self.path, self.data, indent=None)

    def streak(self, today: date) -> int:
        d = today if today.isoformat() in self.data["days"] else today - timedelta(days=1)
        n = 0
        while d.isoformat() in self.data["days"]:
            n, d = n + 1, d - timedelta(days=1)
        return n

    def info(self, today: date) -> dict:
        t = self.data["today"] if self.data["today"].get("day") == today.isoformat() else {}
        days = self.data["days"]
        week = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
        return {"day": today.isoformat(), "streak": self.streak(today),
                "best_day": max(days.values(), default=0), "played": len(days),
                "week": [{"day": d, "stars": days.get(d)} for d in week],
                "answers": t.get("answers", []), "total": len(t.get("items", [])) or PER_DAY,
                "done": today.isoformat() in days, "best": self.data["best"]}  # fmt: skip


def scores(app_) -> Scores:  # noqa: ANN001
    if not hasattr(app_.state, "reto"):
        app_.state.reto = Scores()
    return app_.state.reto


def day_kinds(rng: random.Random) -> list[str]:
    """Variado: música, imágenes y de saber, sin dos seguidas del mismo palo."""
    music = rng.sample(["opening", "ending", "ost", "artista", "mudo"], 4)
    if "opening" not in music:
        music[0] = "opening"
    look = rng.sample(["escena", "portada", "zoom", "personaje"], 3)
    know = rng.sample(["intruso", "voz", "antes", "estudio", "pistas", "parejas", "nota"], 3)
    out = []
    for i in range(4):
        out += [x[i] for x in (music, look, know) if i < len(x)]
    return out


async def _game(request: Request, rng: random.Random, skip: set[str]) -> Game | dict:
    entries = foryou._entries(request.app)
    if len(entries) < MIN_SAGAS:
        return {"items": [], "have": len(entries), "need": MIN_SAGAS}
    client: httpx.AsyncClient = request.app.state.http
    st = foryou.store(request.app)
    prof = await foryou._profile(client, st, entries)
    if prof is None:
        return {"items": [], "error": "AniList no contesta ahora mismo. Prueba en un rato"}
    g = Game(client, st, prof, rng, skip)
    if len(g.sagas) < MIN_SAGAS:
        return {"items": [], "have": len(g.sagas), "need": MIN_SAGAS}
    return g


@router.get("/api/reto")
async def api_reto(request: Request) -> dict:
    """Resumen para la portada de Retos (no prepara nada)."""
    return scores(request.app).info(date.today())


@router.get("/api/reto/hoy")
async def api_reto_today(request: Request) -> dict:
    sc, today = scores(request.app), date.today()
    async with foryou.store(request.app).lock:
        if sc.data["today"].get("day") != today.isoformat():
            rng = random.Random(f"{today.isoformat()}-{random.random()}")
            seen = set(sc.data.get("asked", [])[-200:])  # lo de otros días, que no vuelva
            g = await _game(request, rng, seen)
            if isinstance(g, dict):
                return g
            items = await g.fill(day_kinds(rng), PER_DAY)
            spares = await g.fill(rng.sample(QUIET[:4], 3), SPARES) if items else []
            if len(items) < PER_DAY:
                return {"items": [], "error": "No he podido preparar el reto. Prueba en un rato"}
            sc.data["today"] = {"day": today.isoformat(), "items": items, "spares": spares,
                                "answers": []}  # fmt: skip
            sc.data["asked"] = [*sc.data.get("asked", []), *(q["key"] for q in items)][-300:]
            sc.save()
    t = sc.data["today"]
    return {"items": t["items"], "spares": t["spares"], "info": sc.info(today)}


@router.get("/api/reto/libre")
async def api_reto_free(request: Request, kind: str, skip: str = "") -> dict:
    kinds = list(KINDS) if kind == "todo" else [kind]
    if kind != "todo" and kind not in KINDS:
        return {"items": [], "error": "Ese minijuego no existe"}
    rng = random.Random()
    async with foryou.store(request.app).lock:
        g = await _game(request, rng, set(skip.split("|")) - {""})
        if isinstance(g, dict):
            return g
        rng.shuffle(kinds)
        items = await g.fill(kinds, 4 if len(kinds) == 1 else 5)
        if not items and skip:  # se acabó lo nuevo: vuelta a empezar
            g.skip.clear()
            items = await g.fill(kinds, 4)
    if not items:
        return {"items": [], "error": "Con lo que has visto no me da para este minijuego todavía"}
    return {"items": items, "best": scores(request.app).data["best"].get(kind, 0)}


@router.post("/api/reto")
async def api_reto_answer(request: Request) -> JSONResponse:
    """{i, stars} en el reto de hoy | {kind, score} al acabar un minijuego suelto."""
    from app.webapp import _deny, _json, check_request

    if (why := check_request(request, need_token=True)) is not None:
        return _deny(why)
    body, sc, today = await _json(request), scores(request.app), date.today()
    try:
        if "kind" in body:
            kind, score = str(body["kind"]), int(body["score"])
            if kind not in (*KINDS, "todo") or not 0 <= score < 10000:
                raise ValueError
            best = sc.data["best"].get(kind, 0)
            if score > best:
                sc.data["best"][kind] = score
                sc.save()
            return JSONResponse({"best": max(best, score), "record": score > best > 0})
        i, stars = int(body["i"]), max(0, min(STARS, int(body["stars"])))
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"error": "respuesta no válida"}, status_code=400)
    t = sc.data["today"]
    # Pasadas las doce se puede terminar el de ayer: cuenta para el día que se empezó.
    if t.get("items") and i == len(t["answers"]) < len(t["items"]):
        t["answers"].append(stars)
        if len(t["answers"]) == len(t["items"]):
            sc.data["days"][t["day"]] = sum(t["answers"])
        sc.save()
    return JSONResponse({"info": sc.info(today)})
