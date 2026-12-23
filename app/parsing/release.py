"""Parser de títulos de releases de anime (Nyaa y nombres de fichero)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import IntEnum

IC = re.IGNORECASE


class SubsEs(IntEnum):
    NONE = 0
    MULTI = 1  # "Multi-Subs": probable, sin confirmar
    EXPLICIT = 2  # "Español", "SPA", "Sub_Esp", "Latino"...
    VERIFIED = 3  # pista española comprobada en el vídeo (ffprobe / AnimeTosho)


@dataclass(frozen=True)
class Release:
    raw: str
    group: str | None
    seasons: frozenset[int]
    episodes: tuple[tuple[int, int], ...]
    version: int
    resolution: int | None
    codec: str | None
    subs_es: SubsEs
    is_special: bool
    is_movie: bool
    is_junk: bool
    source: str | None = None  # WEB-DL, WEBRip, WEB, BD, HDTV, DVD

    @property
    def is_pack(self) -> bool:
        return not self.episodes or any(a < b for a, b in self.episodes)

    def has_episode(self, ep: int) -> bool:
        return any(a <= ep <= b for a, b in self.episodes)


_EXT = re.compile(r"\.(?:mkv|mp4|avi|ts|m2ts|webm)$", IC)
_LEAD_GROUP = re.compile(r"^\s*[\[【]([^\]】]+)[\]】]")
_LEAD_BRACKETS = re.compile(r"^(?:\s*[\[【][^\]】]*[\]】])+")
_TRAILING_PARENS = re.compile(r"(?:\s*\([^()]*\))+\s*$")
_SUFFIX_GROUP = re.compile(r"-\s?([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z][A-Za-z0-9]*)*)$")
_JUNK = re.compile(
    r"\b(?:PV|Trailer|Teaser|NCOP|NCED|NCOPED|Creditless|Fonts?)\b|\.(?:zip|rar|iso)$|\biso\b"
    r"|\.ass\b"
    # Solo pistas de audio, sin vídeo ("Individual Audio Language Tracks").
    r"|(?i:\baudio\s+(?:language\s+)?tracks?\b)"
)
# "Movie 01" es el número de película, no un episodio (packs serie + películas).
_MOVIE_NUM = re.compile(r"\b(?:Movie|Gekijouban)\s*0?\d\b", IC)
_MOVIE = re.compile(r"\b(?:Movie|Gekijouban|Eiga)\b|劇場版|剧场版", IC)
# "Special 02", "OVA - 1", "SP 02-03": el número es de un especial, no del episodio.
_SPECIAL_EP = re.compile(r"\b(?:Specials?|OVA|OAD|SP)\s*(?:-\s*)?\d{1,3}(?:\s*-\s*\d{1,3})?\b", IC)
# Fichero suelto de una OVA: "Show - OVA [BD]", "Show OVA [720p]", "[OVA]", "13 OAV [..]".
# No casa con packs tipo "01-12+OVA" o "S1+S2+OVA+Gekijouban" (van pegados a un "+").
_SPECIAL_SOLO = re.compile(
    r"(?:^|\s)(?:OVA|OAD|OAV)(?=\s*(?:[\[\(]|$))|[\[\(](?:OVA|OAD|OAV)[\]\)]", IC
)

_SXXEYY = re.compile(r"\bS(\d{1,2})\s?E(\d{1,4})(?:v(\d))?\b", IC)
# "S01E01-E12", "S01E01-12" (pack con rango; antes que _SXXEYY, que solo vería el E01)
_SXXEYY_RANGE = re.compile(r"\bS(\d{1,2})\s?E(\d{1,4})\s?(?:-|~)\s?E?(\d{1,4})\b", IC)
_ORDINAL_SEASON = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)\s+Season\b", IC)
_SEASON_RANGE = [
    re.compile(r"\bS(\d{1,2})\s*(?:-|~|>|to)\s*S(\d{1,2})\b", IC),
    re.compile(
        r"\b(?:Seasons?|Saisons?|Temporadas?)\s*(\d{1,2})(?:-|~|\s*&\s*|\s*\+\s*)(\d{1,2})\b", IC
    ),
]
# "Edgerunners II - 01", "Overlord III S01E05": numeral romano justo antes del episodio o la
# temporada = temporada (V se excluye: demasiado ambiguo).
_ROMAN_SEASON = re.compile(
    r"(?<![\w'])(II|III|IV|VI|VII|VIII|IX)(?=\s*(?:[-:~]|$)|\s+(?:S\d|\d{1,4}\b|[\[(]))"
)
ROMAN = {"II": 2, "III": 3, "IV": 4, "VI": 6, "VII": 7, "VIII": 8, "IX": 9}
_SEASON_SINGLE = [
    re.compile(r"\b(?:Season|Saison|Temporada)\s*(\d{1,2})\b", IC),
    re.compile(r"\bS(\d{1,2})(?=v\d|\b)", IC),
]

_NOISE = [
    re.compile(r"[\[\(][0-9A-Fa-f]{8}[\]\)]"),  # CRC32
    re.compile(r"\b\d{3,4}x\d{3,4}\b", IC),
    re.compile(r"(?<!\d)(?:2160|1440|1080|720|576|480|360)[pi]\b", IC),
    re.compile(r"\b[xh][ .]?26[45]\b", IC),
    re.compile(r"\b(?:AV1|VP9|MPEG[24]|Ma10p|Hi10p?)\b", IC),
    re.compile(r"\b(?:8|10|12)[- ]?bits?\b", IC),
    re.compile(r"\b(?:AAC|DDP|DD|AC3|E-?AC-?3|FLAC|OPUS|DTS)\s?\d(?:\.\d)?\b", IC),
    re.compile(r"\b\d\.\d\b"),
    re.compile(r"[\(\[]\s*(?:19|20)\d{2}(?:\s*-\s*(?:19|20)\d{2})?\s*[\)\]]"),
    re.compile(r"\bVol(?:ume)?s?\.?\s*\d+(?:\s*(?:&|-|and)\s*(?:Vol\.?\s*)?\d+)?", IC),
    re.compile(r"\b\d{2}-\d{2}\s\d{2}-\d{2}-\d{2}\b"),  # fecha/hora de capturas de TV
    re.compile(r"\b(?:Part|Cour)\.?\s*\d+\b", IC),
]

_EP_STRONG = [
    re.compile(r"\b(?:EP|Episode|Ep)\.?\s?(\d{1,4})(?:v(\d))?\b", IC),
    re.compile(r"第(\d{1,4})[话話集回]"),
    re.compile(r"#(\d{1,4})\b"),
    re.compile(r"(?:^|\s)-\s(\d{1,4})(?:v(\d))?(?=$|[\s\[\(【])"),
    re.compile(r"[\[【](\d{1,4})(?:v(\d))?(?:\s+-\s+[^\]】]*)?[\]】]", IC),
]
_EP_RANGE = re.compile(
    r"(?:(?<=第)|(?<![\w.]))(\d{1,4})(?:v\d)?(?:-(?=\d)|\s*~\s*)(\d{1,4})(?:v\d)?"
    r"(?:(?=[话話集])|(?![\w.]))"
)
_EP_PAIR = re.compile(r"(?<![\w.])(\d{1,4})\s*&\s*(\d{1,4})(?![\w.])")
_EP_BARE = re.compile(r"(?<=\s)(\d{1,4})(?:v(\d))?(?=\s*(?:[\[\(【]|$))")

_RES_WXH = re.compile(r"\b\d{3,4}x(\d{3,4})\b", IC)
_RES_P = re.compile(r"(?<!\d)(2160|1440|1080|720|576|480|360)[pi]\b", IC)
_RES_4K = re.compile(r"\b(?:4K|UHD)\b", IC)
_VERSION = re.compile(r"(?:\d|\b)v([2-9])\b", IC)

_ES = re.compile(r"\b(?:spa(?:-la)?|esp|español|espanol|castellano|latinos?)\b|sub[\s._-]*esp", IC)
_MULTI = re.compile(r"\bmulti(?:ple)?[\s._-]?sub(?:s|titles?)?\b", IC)


def _normalize(raw: str) -> str:
    s = _EXT.sub("", raw.strip()).replace("_", " ")
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)  # puntos de nombres scene, no los de "2.0"
    # Trackers en español: "[Cap.101]" = temporada 1, episodio 01 ("Cap.1203" = T12 E03).
    s = re.sub(r"\bCap(?:[ií]tulo)?\s?(\d{1,2})(\d{2})\b", r"S\1E\2", s, flags=re.IGNORECASE)
    # "1x01", "01x01-04" (temporada x episodio; no confunde "1920x1080": pide límite de palabra)
    s = re.sub(r"\b(\d{1,2})x(\d{2,3})(?:-(\d{2,3}))?\b",
               lambda m: f"S{m[1]}E{m[2]}" + (f"-E{m[3]}" if m[3] else ""), s)  # fmt: skip
    return re.sub(r"\s+", " ", s).strip()


def _group(raw: str, norm: str) -> str | None:
    m = _LEAD_GROUP.match(raw)
    if m:
        return m.group(1).strip()
    tail = _TRAILING_PARENS.sub("", norm)
    m = _SUFFIX_GROUP.search(tail)
    return m.group(1) if m else None


def _resolution(s: str) -> int | None:
    if m := _RES_WXH.search(s):
        h = int(m.group(1))
        return 1080 if h == 1440 else h
    if m := _RES_P.search(s):
        v = int(m.group(1))
        return 1080 if v == 1440 else v
    return 2160 if _RES_4K.search(s) else None


_SOURCES = (
    ("WEB-DL", r"\bWEB[ .-]?DL\b"),
    ("WEBRip", r"\bWEB[ .-]?Rip\b"),
    ("BD", r"\b(?:BD(?:Rip|Remux|MV)?|Blu[ .-]?Ray|BD\d{3,4}p?)\b"),
    ("HDTV", r"\bHDTV(?:Rip)?\b"),
    ("DVD", r"\bDVD(?:Rip)?\b"),
    ("WEB", r"\bWEB\b"),
)


def _source(s: str) -> str | None:
    return next((name for name, rx in _SOURCES if re.search(rx, s, IC)), None)


def _codec(s: str) -> str | None:
    if re.search(r"\b(?:HEVC|[xh][ .]?265)\b", s, IC):
        return "HEVC"
    if re.search(r"\bAV1\b", s, IC):
        return "AV1"
    if re.search(r"\b(?:AVC|[xh][ .]?264)\b", s, IC):
        return "AVC"
    return None


def _subs(s: str) -> SubsEs:
    if _ES.search(s):
        return SubsEs.EXPLICIT
    if _MULTI.search(s):
        return SubsEs.MULTI
    return SubsEs.NONE


def _merge(ranges: list[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    """Quita duplicados y rangos contenidos en otros."""
    uniq = sorted(set(ranges))
    return tuple(r for r in uniq if not any(o != r and o[0] <= r[0] and r[1] <= o[1] for o in uniq))


def parse_release(raw: str, known_numbers: frozenset[int] = frozenset()) -> Release:
    """`known_numbers`: números que forman parte del título del anime (p.ej. 86, 8, 100)."""
    norm = _normalize(raw)
    group = _group(raw, norm)
    rest = _LEAD_GROUP.sub(" ", norm, count=1) if _LEAD_GROUP.match(norm) else norm

    seasons: set[int] = set()
    episodes: list[tuple[int, int]] = []
    version = 1
    is_special = False

    def take(m: re.Match[str]) -> str:
        return " " * (m.end() - m.start())

    roman = _ROMAN_SEASON.search(rest)  # antes de borrar SxxEyy (va justo detrás)
    for m in _SXXEYY_RANGE.finditer(rest):
        s, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a < b:
            seasons.add(s)
            episodes.append((a, b))
            is_special |= s == 0
    rest = _SXXEYY_RANGE.sub(lambda m: take(m) if int(m[2]) < int(m[3]) else m[0], rest)
    for m in _SXXEYY.finditer(rest):
        s, e = int(m.group(1)), int(m.group(2))
        seasons.add(s)
        episodes.append((e, e))
        is_special |= s == 0
        if m.group(3):
            version = int(m.group(3))
    rest = _SXXEYY.sub(take, rest)

    for m in _ORDINAL_SEASON.finditer(rest):
        seasons.add(int(m.group(1)))
    rest = _ORDINAL_SEASON.sub(take, rest)
    for rx in _SEASON_RANGE:
        for m in rx.finditer(rest):
            a, b = int(m.group(1)), int(m.group(2))
            if a < b <= a + 10:
                seasons.update(range(a, b + 1))
        rest = rx.sub(take, rest)
    for rx in _SEASON_SINGLE:
        seasons.update(int(m.group(1)) for m in rx.finditer(rest))
        rest = rx.sub(take, rest)

    if seasons <= {1} and roman:
        seasons = {ROMAN[roman.group(1)]}

    for rx in _NOISE:
        rest = rx.sub(take, rest)
    movie_num = bool(_MOVIE_NUM.search(rest))
    rest = _MOVIE_NUM.sub(take, rest)
    special_marker = bool(_SPECIAL_EP.search(rest) or _SPECIAL_SOLO.search(rest))
    rest = _SPECIAL_EP.sub(take, rest)

    for m in _EP_RANGE.finditer(rest):
        a, b = int(m.group(1)), int(m.group(2))
        if a < b <= a + 2000:
            episodes.append((a, b))
    for m in _EP_PAIR.finditer(rest):
        a, b = int(m.group(1)), int(m.group(2))
        if b == a + 1:
            episodes.append((a, b))
    rest_no_ranges = _EP_PAIR.sub(take, _EP_RANGE.sub(take, rest))
    for rx in _EP_STRONG:
        for m in rx.finditer(rest_no_ranges):
            e = int(m.group(1))
            episodes.append((e, e))
            if m.lastindex and m.lastindex >= 2 and m.group(2):
                version = int(m.group(2))

    if not episodes:
        body = _LEAD_BRACKETS.sub("", rest_no_ranges).strip()
        for m in _EP_BARE.finditer(" " + body):
            e = int(m.group(1))
            if m.start() > 1 and e not in known_numbers:
                episodes.append((e, e))
                if m.group(2):
                    version = int(m.group(2))
                break

    if version == 1 and (m := _VERSION.search(norm)):
        version = int(m.group(1))

    merged = _merge(episodes)
    return Release(
        raw=raw,
        group=group,
        seasons=frozenset(seasons),
        episodes=merged,
        version=version,
        resolution=_resolution(norm),
        codec=_codec(norm),
        subs_es=_subs(norm),
        is_special=is_special or (special_marker and not merged),
        is_movie=(movie_num or (bool(_MOVIE.search(norm)) and not merged)) and not seasons,
        is_junk=bool(_JUNK.search(raw)),
        source=_source(norm),
    )


def matches(rel: Release, ep: int | None, season: int | None) -> bool:
    """¿El release contiene el episodio pedido? `ep=None` → película.
    `season=None` → temporada desconocida (no se filtra por temporada)."""
    if rel.is_junk:
        return False
    if ep is None:
        return rel.is_movie or (not rel.episodes and not rel.seasons)
    if rel.is_special or rel.is_movie:
        return False
    if season is not None:
        if rel.seasons and season not in rel.seasons:
            return False
        if not rel.seasons and season > 1:
            return False
    if rel.episodes:
        return rel.has_episode(ep)
    return True


def season_from_title(title: str) -> int | None:
    """Temporada indicada en un título de Kitsu ("2nd Season", "Season 2", "S2")."""
    rel = parse_release(title)
    return min(rel.seasons) if rel.seasons else None


# Palabras que no distinguen una entrada de otra: partículas, tipo de obra y temporada
# (la temporada ya la resuelve el filtro de temporadas).
_NEUTRAL = {
    "a", "an", "and", "the", "of", "on", "in", "to", "no", "ga", "wo", "wa", "ni", "de", "e",
    "movie", "movies", "gekijouban", "eiga", "special", "specials", "ova", "oad", "ona", "tv",
    "season", "seasons", "part", "cour", "final",
}  # fmt: skip
_SEASONISH = re.compile(r"^(?:\d+|\d+(?:st|nd|rd|th)|s\d+)$")


def title_tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def has_title(raw: str, bases: list[str]) -> bool:
    """¿El nombre lleva de verdad alguno de los títulos? Nyaa casa por el principio de cada
    palabra: "Dan da dan" encuentra "[DantalianSubs] Yofukashi…" o "The Dangers in My Heart".
    Vale cada palabra entera (o su principio si es larga) o el título todo junto."""
    tokens = title_tokens(_fold(raw))
    words, glued = set(tokens), "".join(tokens)
    for base in bases:
        want = title_tokens(_fold(base))
        if not want:
            return True  # título sin letras latinas: no se puede comprobar
        if len(joined := "".join(want)) >= 5 and joined in glued:
            return True
        if all(w in words or (len(w) >= 5 and any(x.startswith(w) for x in words)) for w in want):
            return True
    return False


def distinctive_tokens(title: str, own: set[str]) -> tuple[str, ...]:
    """Palabras de `title` que no están en los títulos propios (`own`) ni son neutras."""
    return tuple(
        t
        for t in title_tokens(title)
        if t not in own and t not in _NEUTRAL and not _SEASONISH.match(t)
    )


def is_other_entry(rel: Release, markers: tuple[tuple[str, ...], ...]) -> bool:
    """¿El release es de otra entrada de la franquicia (secuela con nombre, spin-off, película)?
    `markers`: por cada título hermano, sus palabras distintivas en orden; basta con que
    aparezcan las dos primeras (o la única) para considerarlo de esa entrada."""
    text = rel.raw
    if rel.group:
        text = text.replace(rel.group, " ", 1)
    tokens = set(title_tokens(text))
    return any(m and set(m[:2]) <= tokens for m in markers)
