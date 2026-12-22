"""Preparar un ASS/SRT para traducir y rehacerlo con el texto traducido.

Tiempos, estilos y cabeceras no se tocan. De cada línea se traduce solo el texto: las
etiquetas del principio y del final se guardan aparte (no cuestan crédito); las del medio y
los saltos de línea pasan a marcas `<x id="N"/>` y se restauran después. Karaoke, dibujos y
líneas sin letras se copian tal cual; el texto repetido se traduce una vez.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from xml.sax.saxutils import escape, unescape

TAG_ASS = re.compile(r"(\{[^}]*\}|\\[Nnh])")
TAG_SRT = re.compile(r"(<[^>]+>|\{[^}]*\}|\n)")
KARAOKE = re.compile(r"\\[kK][fo]?\d")
DRAWING = re.compile(r"\\p[1-9]")
LETTER = re.compile(r"[^\W\d_]")
MARK = re.compile(r'<x id="(\d+)"\s*/>')
SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
ASS_FORMAT = [
    "layer",
    "start",
    "end",
    "style",
    "name",
    "marginl",
    "marginr",
    "marginv",
    "effect",
    "text",
]
_ENTITIES = {"&apos;": "'", "&quot;": '"'}


@dataclass
class Segment:
    head: str
    body: str  # XML: texto escapado + marcas
    tail: str
    marks: list[str]


@dataclass
class Entry:
    prefix: str  # ASS: "Dialogue: …," hasta el campo Text
    start: float
    end: float
    text: str
    seg: Segment | None  # None = no se traduce
    translated: str | None = None
    line_no: int = -1


def split(text: str, tag_re: re.Pattern) -> Segment | None:
    parts = [(i % 2 == 1, p) for i, p in enumerate(tag_re.split(text)) if p]
    i, j = 0, len(parts)
    while i < j and (parts[i][0] or not parts[i][1].strip()):
        i += 1
    while j > i and (parts[j - 1][0] or not parts[j - 1][1].strip()):
        j -= 1
    marks: list[str] = []
    body = ""
    for is_tag, p in parts[i:j]:
        if is_tag:
            body += f'<x id="{len(marks)}"/>'
            marks.append(p)
        else:
            body += escape(p)
    if not LETTER.search(MARK.sub("", body)):
        return None
    head = "".join(p for _, p in parts[:i])
    tail = "".join(p for _, p in parts[j:])
    return Segment(head, body, tail, marks)


def restore(seg: Segment, xml: str) -> tuple[str, bool]:
    """Texto final de la línea. Si las marcas no vuelven todas y una vez cada una, se
    quitan (se pierden las etiquetas del medio, no la traducción): devuelve ok=False."""
    ids = sorted(int(m) for m in MARK.findall(xml))
    text = unescape(xml, _ENTITIES)
    if ids == list(range(len(seg.marks))):
        text = MARK.sub(lambda m: seg.marks[int(m[1])], text)
        ok = True
    else:
        text = re.sub(r" {2,}", " ", MARK.sub(" ", text)).strip()
        ok = False
    return seg.head + text + seg.tail, ok


def _ass_time(s: str) -> float:
    h, m, sec = s.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def _srt_time(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def skip_ass(style: str, text: str) -> bool:
    s = style.lower()
    return "kara" in s or "romaji" in s or bool(KARAOKE.search(text) or DRAWING.search(text))


class SubText:
    def __init__(self, kind: str, lines: list[str], entries: list[Entry]) -> None:
        self.kind = kind  # "ass" | "srt"
        self.lines = lines
        self.entries = entries
        self.bad_marks = 0

    @classmethod
    def parse(cls, text: str) -> SubText:
        text = text.lstrip("\ufeff").replace("\r\n", "\n")
        if "[Events]" in text or "[Script Info]" in text[:2000]:
            return cls._parse_ass(text)
        return cls._parse_srt(text)

    @classmethod
    def _parse_ass(cls, text: str) -> SubText:
        lines = text.split("\n")
        entries: list[Entry] = []
        in_events, fmt = False, ASS_FORMAT
        for n, line in enumerate(lines):
            s = line.strip()
            if s.startswith("["):
                in_events = s.lower() == "[events]"
            elif in_events and s.startswith("Format:"):
                fmt = [f.strip().lower() for f in s[7:].split(",")]
            elif in_events and line.startswith("Dialogue:"):
                fields = line[9:].split(",", len(fmt) - 1)
                if len(fields) < len(fmt):
                    continue
                f = dict(zip(fmt, fields, strict=True))
                body = fields[-1]
                seg = None if skip_ass(f.get("style", ""), body) else split(body, TAG_ASS)
                entries.append(
                    Entry(
                        line[: len(line) - len(body)],
                        _ass_time(f["start"]),
                        _ass_time(f["end"]),
                        body,
                        seg,
                        line_no=n,
                    )
                )
        return cls("ass", lines, entries)

    @classmethod
    def _parse_srt(cls, text: str) -> SubText:
        entries: list[Entry] = []
        for block in re.split(r"\n\s*\n", text.strip()):
            rows = block.split("\n")
            for k, row in enumerate(rows):
                if m := SRT_TIME.search(row):
                    g = [int(x) for x in m.groups()]
                    start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                    end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                    body = "\n".join(rows[k + 1 :])
                    entries.append(Entry("", start, end, body, split(body, TAG_SRT)))
                    break
        return cls("srt", [], entries)

    def unique_bodies(self) -> list[str]:
        """En orden de aparición en pantalla: lo primero que se ve, lo primero que se traduce."""
        timed = sorted((e for e in self.entries if e.seg), key=lambda e: e.start)
        return list(dict.fromkeys(e.seg.body for e in timed))

    def covered_until(self, translations: dict[str, str]) -> float:
        """Segundo hasta el que está todo traducido (inf = entero)."""
        left = [e.start for e in self.entries if e.seg and e.seg.body not in translations]
        return min(left, default=float("inf"))

    def apply(self, translations: dict[str, str]) -> None:
        self.bad_marks = 0
        for e in self.entries:
            if e.seg and (xml := translations.get(e.seg.body)) is not None:
                text, ok = restore(e.seg, xml)
                self.bad_marks += not ok
                e.translated = text.replace("\n", "\\N") if self.kind == "ass" else text

    def to_ass(self) -> str:
        lines = list(self.lines)
        for e in self.entries:
            if e.translated is not None:
                lines[e.line_no] = e.prefix + e.translated
        return "\n".join(lines)

    def to_srt(self) -> str:
        """SRT con texto limpio: sin etiquetas ASS, ni karaoke ni dibujos; las líneas
        repetidas (capas, carteles fotograma a fotograma) se funden."""
        cues: list[list] = []
        for e in self.entries:
            if self.kind == "ass":
                if e.seg is None:
                    continue
                t = re.sub(r"\{[^}]*\}", "", e.translated or e.text).replace("\\h", " ")
                t = "\n".join(x.strip() for x in re.split(r"\\[Nn]", t) if x.strip())
            else:
                t = (e.translated or e.text).strip()
            if t:
                cues.append([e.start, e.end, t])
        cues.sort(key=lambda c: (c[0], c[1]))
        out: list[list] = []
        last: dict[str, list] = {}
        for c in cues:
            p = last.get(c[2])
            if p is not None and c[0] <= p[1] + 0.05:
                p[1] = max(p[1], c[1])
                continue
            out.append(c)
            last[c[2]] = c
        return "".join(
            f"{i}\n{_srt_time(s)} --> {_srt_time(e)}\n{t}\n\n" for i, (s, e, t) in enumerate(out, 1)
        )
