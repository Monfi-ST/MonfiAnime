"""Nombre en inglés de cada anime. Kitsu y AniList dan primero el japonés (romaji) y muchos no se
reconocen; se enseña el inglés y el japonés queda debajo. Por dentro (torrents, historial,
sincronización) se sigue usando el de siempre: esto solo añade `title_en`.

`titles.json` = {romaji: inglés} de los ~3500 animes más vistos (AniList, repasado a mano). Si una
temporada no está, vale el nombre de la serie: "Sousou no Frieren 3rd Season" → "Frieren… Season 3".
"""

import json
import re
from functools import cache, lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("titles.json")
# fmt: off
# ruff: noqa: E501
# Los que Kitsu escribe de otra manera que AniList.
KITSU = {
    "5-toubun no Hanayome": "The Quintessential Quintuplets",
    "5-toubun no Hanayome ∬": "The Quintessential Quintuplets 2",
    "Yahari Ore no Seishun Love Comedy wa Machigatteiru.": "My Teen Romantic Comedy SNAFU",
    "Yahari Ore no Seishun Love Comedy wa Machigatteiru. Zoku": "My Teen Romantic Comedy SNAFU TOO!",
    "Yahari Ore no Seishun Love Comedy wa Machigatteiru. Kan": "My Teen Romantic Comedy SNAFU Climax!",
    "Tokidoki Bosotto Russiago de Dereru Tonari no Alya-san": "Alya Sometimes Hides Her Feelings in Russian",
    "Dosanko Gyaru wa Namaramenkoi": "Hokkaido Gals Are Super Adorable!",
    "Tomei na Yoru ni Kakeru-kun to, Menimienai Koi wo Shita": "Love Unseen Beneath the Clear Night Sky",
}
# fmt: on
_ORDINAL = re.compile(r"\b(\d+)(?:st|nd|rd|th) (Season|Cour)\b", re.I)


def _words(s: str) -> list[str]:
    s = s.replace("×", " x ").replace("√", " ").replace("ū", "uu").replace("ō", "ou")
    return re.findall(r"\w+", s.lower())


def norm(s: str) -> str:
    """Para comparar: "Tensai-tachi" y "Tensaitachi" son lo mismo."""
    return "".join(_words(s))


@cache
def _table() -> tuple[dict[str, str], dict[str, str]]:
    """Por el nombre tal cual (distingue "Nisekoi" de "Nisekoi:") y por `norm`."""
    try:
        data = json.loads(PATH.read_text("utf-8")) | KITSU
    except (OSError, ValueError):
        return {}, {}
    loose: dict[str, str] = {}
    for k, v in data.items():  # va de más a menos visto: gana el más conocido
        loose.setdefault(norm(k), v)
    return {k.lower(): v for k, v in data.items()}, loose


@lru_cache(4096)
def english(title: str) -> str:
    """Nombre en inglés, o "" si no se conoce o es el mismo."""
    exact, loose = _table()
    hit = exact.get(title.strip().lower()) or loose.get(norm(title)) or _by_series(title, loose)
    return "" if norm(hit) == norm(title) else hit


def _by_series(title: str, table: dict[str, str]) -> str:
    cuts = [m.end() for m in re.finditer(r"\w+", title)][1:-1]
    for end in reversed(cuts):
        base = norm(title[:end])
        if len(base) < 6 or (en := table.get(base)) is None:
            continue
        while title[end] in "!?.":
            end += 1
        rest = _ORDINAL.sub(lambda m: f"{m[2]} {m[1]}", title[end:]).strip()
        rest = re.sub(r"^[:\-–]\s*", ": ", rest)
        return en + (rest if rest.startswith(":") else " " + rest)
    return ""


def with_en(x: dict) -> dict:
    """Le pone `title_en` a una ficha del historial, de las listas o de una fuente que no lo trae."""
    title, en = x.get("title") or "", x.get("title_en") or ""
    return x | {"title_en": english(title) if not en or norm(en) == norm(title) else en}


def shown(x: dict) -> str:
    """El que se enseña de una ficha."""
    return with_en(x)["title_en"] or x.get("title") or ""


def romaji(x: dict) -> str:
    """El japonés, si se enseña en inglés."""
    return (x.get("title") or "") if with_en(x)["title_en"] else ""
