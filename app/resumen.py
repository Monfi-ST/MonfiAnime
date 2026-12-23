""" "Tu resumen": lo que has visto, contado de un vistazo (horas, notas, géneros, voces…)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

import httpx
from fastapi import APIRouter, Request, Response

from app import foryou
from app.reto import GENRES
from app.watch import eps_of

router = APIRouter()
DEFAULT_MIN = 24  # minutos de un episodio si AniList no lo dice
FILM_MIN = 100
# Según el género que más te tira (comparado con lo normal, no el que más se repite).
SOUL = {
    "Romance": ("Alma romántica", "Vienes por la trama y te quedas por la confesión del ep 11."),
    "Drama": ("Corazón de cristal", "Si no duele un poco, no es para ti."),
    "Slice of Life": ("Espíritu tranquilo", "Una tarde, una manta y que no pase nada."),
    "Comedy": ("Risa fácil", "La vida ya es seria: el anime, para reírse."),
    "Action": ("Modo combate", "Si a mitad de episodio nadie grita su ataque, algo falta."),
    "Adventure": ("Culo inquieto", "Siempre con la mochila lista para el siguiente mundo."),
    "Fantasy": ("De otro mundo", "Magia, gremios y un mapa enorme: ahí vives tú."),
    "Supernatural": ("Imán de espíritus", "Lo normal te aburre; lo raro te encuentra."),
    "Sci-Fi": ("Mente del futuro", "Líneas temporales, máquinas y muchas preguntas."),
    "Psychological": ("Mente retorcida", "Te gusta acabar mirando a la pared."),
    "Mystery": ("Detective de sofá", "En el ep 3 ya tienes una teoría."),
    "Thriller": ("Pulso acelerado", "Un episodio más. Siempre uno más."),
    "Horror": ("Sangre fría", "Con la luz apagada, por supuesto."),
    "Sports": ("Espíritu de equipo", "Lloras con partidos de deportes que no sigues."),
    "Music": ("Oído fino", "El opening no se salta. Nunca."),
    "Ecchi": ("Sin vergüenza", "Dices que es por la animación. Vale."),
    "Mecha": ("Piloto nato", "Súbete al robot. Tú ya estás dentro."),
    "Mahou Shoujo": ("Corazón mágico", "La transformación entera, sin saltar."),
}
# Cuánto sale cada género en un anime cualquiera de los conocidos (reparto aproximado).
USUAL = {"Comedy": 0.5, "Action": 0.42, "Drama": 0.36, "Fantasy": 0.33, "Romance": 0.3,
         "Adventure": 0.25, "Slice of Life": 0.24, "Supernatural": 0.24, "Sci-Fi": 0.2,
         "Ecchi": 0.12, "Mystery": 0.11, "Psychological": 0.1, "Sports": 0.06, "Thriller": 0.06,
         "Horror": 0.05, "Mecha": 0.06, "Music": 0.05, "Mahou Shoujo": 0.03}  # fmt: skip


def build(entries: list[dict], prof) -> dict:  # noqa: ANN001
    minutes = eps_total = films = 0
    by_id = {}
    for e in entries:
        by_id[e["id"]] = [n for n, v in eps_of(e).items() if v.get("done")]
    ids = {s["kitsu"]: a for a, s in prof.seen.items()}
    longest = (0, None)
    for k, done in by_id.items():
        m = prof.media.get(ids.get(k, -1)) or {}
        film = done == [0]
        each = m.get("duration") or (FILM_MIN if film else DEFAULT_MIN)
        minutes += each * len(done)
        films += film
        eps_total += 0 if film else len(done)
        if len(done) > longest[0]:
            longest = (len(done), ids.get(k))
    media, n = prof.media, max(1, len(prof.media))

    genres = Counter(g for m in media.values() for g in m.get("genres") or [])
    pull = {g: c / n / USUAL.get(g, 0.2) for g, c in genres.items() if c >= max(3, n * 0.06)}
    soul = max((g for g in pull if g in SOUL), key=pull.get, default=None)

    rated = {a: s["score"] for a, s in prof.seen.items() if s["score"] is not None and a in media}
    top = sorted(rated, key=lambda a: (-rated[a], -(media[a].get("averageScore") or 0)))
    best: list[int] = []
    for a in top:  # uno por saga: si no, salen cinco temporadas de lo mismo
        if prof.saga(a) not in {prof.saga(b) for b in best}:
            best.append(a)
        if len(best) == 5:
            break
    gaps = {
        a: rated[a] - media[a]["averageScore"] / 10 for a in rated if media[a].get("averageScore")
    }
    love = max(gaps, key=gaps.get, default=None)
    hate = min(gaps, key=gaps.get, default=None)

    def versus(a: int | None) -> dict | None:
        return None if a is None else prof.card(a) | {"world": media[a]["averageScore"] / 10}

    years = Counter(m["seasonYear"] for m in media.values() if m.get("seasonYear"))
    old = min((a for a in media if media[a].get("seasonYear")),
              key=lambda a: media[a]["seasonYear"], default=None)  # fmt: skip
    studios: dict[str, list[int]] = defaultdict(list)
    for a, m in media.items():
        for s in ((m.get("studios") or {}).get("nodes") or [])[:1]:
            studios[s["name"]].append(a)
    top_studios = sorted(studios.items(), key=lambda x: -len(x[1]))[:3]
    voices = sorted(prof.voices(), key=lambda v: -v["total"])[:3]
    return {
        "animes": len(by_id), "episodes": eps_total, "films": films,
        "minutes": minutes, "hours": round(minutes / 60),
        "soul": {"name": SOUL[soul][0], "text": SOUL[soul][1], "genre": GENRES[soul]}
                if soul else None,
        "genres": [{"name": GENRES.get(g, g), "n": c, "pct": round(100 * c / n)}
                   for g, c in genres.most_common(6)],
        "top": [prof.card(a) for a in best],
        "rated": len(rated),
        "mean": round(sum(rated.values()) / len(rated), 1) if rated else None,
        "world_gap": round(sum(gaps.values()) / len(gaps), 1) if gaps else None,
        "spread": [sum(1 for s in rated.values() if min(9, int(s)) == i) for i in range(10)],
        "love": versus(love) if love is not None and gaps[love] >= 0.8 else None,
        "hate": versus(hate) if hate is not None and gaps[hate] <= -0.8 else None,
        "years": [{"y": y, "n": years.get(y, 0)} for y in range(min(years), max(years) + 1)]
                 if years else [],
        "oldest": prof.card(old) | {"year": media[old]["seasonYear"]} if old else None,
        "studios": [{"name": s, "n": len(x), "posters": [prof.card(a)["poster"] for a in x[:4]]}
                    for s, x in top_studios],
        "voices": [{"id": v["id"], "name": v["name"], "image": v["image"], "n": v["total"],
                    "roles": [ch["name"]["full"] for _, ch in v["roles"][:3]]} for v in voices],
        "longest": prof.card(longest[1]) | {"n": longest[0]}
                   if longest[1] in media and longest[0] > 1 else None,
    }  # fmt: skip


@router.get("/api/resumen")
async def api_resumen(request: Request) -> dict:
    entries = foryou._entries(request.app)
    if len(entries) < 3:
        return {"need": 3, "have": len(entries)}
    client: httpx.AsyncClient = request.app.state.http
    st = foryou.store(request.app)
    async with st.lock:
        prof = await foryou._profile(client, st, entries)
    if prof is None or not prof.media:
        return {"error": "AniList no contesta ahora mismo. Prueba en un rato"}
    return build(entries, prof)


@router.get("/api/img")
async def api_img(request: Request, u: str) -> Response:
    """Carátulas de AniList y Kitsu servidas desde aquí: para guardar el resumen como imagen, el
    navegador exige que las fotos sean de la propia app."""
    if not re.match(r"https://(s4\.anilist\.co|media\.kitsu\.(app|io))/[\w./%-]+$", u):
        return Response(status_code=400)
    try:
        r = await request.app.state.http.get(u, timeout=10)
        r.raise_for_status()
    except httpx.HTTPError:
        return Response(status_code=502)
    kind = r.headers.get("content-type", "")
    if not kind.startswith("image/") or "svg" in kind or len(r.content) > 5_000_000:
        return Response(status_code=502)
    return Response(r.content, media_type=kind, headers={"Cache-Control": "max-age=86400"})
