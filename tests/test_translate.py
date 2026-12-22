import asyncio
import copy
import json
import logging
from pathlib import Path

import httpx
import pytest

from app.subs.manager import SubsManager
from app.subs.translate import QuotaExceeded, Usage
from app.subs.translate.deepl import DeepL, batches
from app.subs.translate.service import TranslationService
from app.subs.translate.subtext import TAG_ASS, SubText, restore, split
from tests import test_subs as ts
from tests.test_subs import fake_alass  # noqa: F401

FIX = Path(__file__).parent / "fixtures"
TRANSLATE = json.loads((FIX / "deepl_translate.json").read_text("utf-8"))
USAGE = json.loads((FIX / "deepl_usage.json").read_text("utf-8"))

# Líneas reales de la pista "English[MK] Full" de Judas (Chuunibyou S2E11).
ASS = """﻿[Script Info]
PlayResX: 1280

[V4+ Styles]
Style: Default,Quattrocento Sans,50

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 10,0:00:03.15,0:00:04.15,Default,,0,0,0,,Shichimiya?{Matched to S2E10}
Dialogue: 0,0:00:36.02,0:00:37.52,mail-1,,0,0,0,,{\\fs20\\an7\\pos(516.571,312)}The water mage's offensive \\Ngrows stronger. Backup.
Dialogue: 2,0:02:09.66,0:02:10.99,op kara,,0,0,0,,{\\blur2\\an7}{\\k5}{\\k28}ho{\\k20}n{\\k22}tou
Dialogue: 0,0:02:09.57,0:02:09.66,op trans,,0,0,0,,{\\1a&HFF&\\an3}That's the truth
Dialogue: 2,0:02:09.57,0:02:09.66,op trans,,0,0,0,,{\\alpha&H30&\\an3}That's the truth
Dialogue: 1,0:09:24.63,0:09:24.67,phone,,0,0,0,,{\\fs18\\pos(458.755,296.23)}New Message
Dialogue: 1,0:09:24.67,0:09:24.71,phone,,0,0,0,,{\\fs18\\pos(458.792,296.232)}New Message
Dialogue: 0,0:10:00.00,0:10:01.00,Sign,,0,0,0,,{\\p1}m 0 0 l 100 0 100 100
Dialogue: 10,0:10:13.22,0:10:15.35,Default,,0,0,0,,Your {\\i1}other{\\i0} self & me?
Comment: 0,0:10:13.22,0:10:15.35,Default,,0,0,0,,note
Dialogue: 10,0:10:16.00,0:10:17.00,Default,,0,0,0,,...
"""


def fake_es(line: str) -> str:
    return "ES[" + line + "]"


class FakeTranslator:
    name = "fake"

    def __init__(self, used: int = 0, limit: int | None = 1000, fn=fake_es) -> None:
        self.used, self.limit, self.fn = used, limit, fn
        self.calls: list[list[str]] = []

    async def translate(self, lines: list[str], context: str) -> list[str]:
        self.calls.append(lines)
        self.used += sum(len(x) for x in lines)
        return [self.fn(x) for x in lines]

    async def usage(self) -> Usage | None:
        return Usage(self.used, self.limit)


# --- procesado de ASS/SRT --------------------------------------------------------


def test_split_keeps_edge_tags_and_marks_inner_ones() -> None:
    seg = split("{\\an8}Your {\\i1}other{\\i0} self\\Nand me & you{\\c&HFF&}", TAG_ASS)
    assert seg.head == "{\\an8}" and seg.tail == "{\\c&HFF&}"
    assert seg.body == 'Your <x id="0"/>other<x id="1"/> self<x id="2"/>and me &amp; you'
    assert seg.marks == ["{\\i1}", "{\\i0}", "\\N"]
    # Las marcas pueden volver en otro orden de texto: se restauran por id.
    text, ok = restore(seg, 'Tu <x id="0"/>otro<x id="1"/> yo<x id="2"/>y yo &amp; tú')
    assert ok and text == "{\\an8}Tu {\\i1}otro{\\i0} yo\\Ny yo & tú{\\c&HFF&}"
    assert split("{\\an8}...", TAG_ASS) is None  # sin letras


def test_restore_drops_tags_when_marks_are_lost() -> None:
    seg = split("Your {\\i1}other{\\i0} self", TAG_ASS)
    for bad in ('Tu <x id="0"/>otro yo', 'Tu <x id="0"/>otro<x id="0"/> yo'):
        text, ok = restore(seg, bad)
        assert not ok and text == "Tu otro yo"


def test_ass_roundtrip_keeps_times_styles_and_skips_karaoke() -> None:
    sub = SubText.parse(ASS)
    assert sub.kind == "ass"
    sent = sub.unique_bodies()
    assert sent == [
        "Shichimiya?",
        'The water mage\'s offensive <x id="0"/>grows stronger. Backup.',
        "That's the truth",  # dos capas, una vez
        "New Message",  # cartel fotograma a fotograma, una vez
        'Your <x id="0"/>other<x id="1"/> self &amp; me?',
    ]
    sub.apply({x: fake_es(x) for x in sent})
    out = SubText.parse(sub.to_ass())
    assert [e.prefix for e in out.entries] == [e.prefix for e in sub.entries]
    lines = sub.to_ass().split("\n")
    assert lines[:8] == ASS.lstrip("﻿").split("\n")[:8]  # cabeceras intactas
    assert (
        lines[8]
        == "Dialogue: 10,0:00:03.15,0:00:04.15,Default,,0,0,0,,ES[Shichimiya?]{Matched to S2E10}"
    )
    assert "{\\k5}{\\k28}ho{\\k20}n{\\k22}tou" in lines[10]  # karaoke tal cual
    assert lines[15].endswith("{\\p1}m 0 0 l 100 0 100 100")
    assert lines[16].endswith(",,ES[Your {\\i1}other{\\i0} self & me?]")
    assert lines[17] == "Comment: 0,0:10:13.22,0:10:15.35,Default,,0,0,0,,note"


def test_ass_flattens_to_clean_srt() -> None:
    sub = SubText.parse(ASS)
    sub.apply({x: x.replace("&amp;", "y") for x in sub.unique_bodies()})
    assert sub.to_srt() == (
        "1\n00:00:03,150 --> 00:00:04,150\nShichimiya?\n\n"
        "2\n00:00:36,020 --> 00:00:37,520\nThe water mage's offensive\ngrows stronger. Backup.\n\n"
        "3\n00:02:09,570 --> 00:02:09,660\nThat's the truth\n\n"
        "4\n00:09:24,630 --> 00:09:24,710\nNew Message\n\n"
        "5\n00:10:13,220 --> 00:10:15,350\nYour other self y me?\n\n"
    )


def test_srt_reference() -> None:
    src = "1\n00:00:01,000 --> 00:00:02,500\n<i>Hello</i>\nthere\n\n2\n00:00:03,000 --> 00:00:04,000\n♪\n"
    sub = SubText.parse(src)
    assert sub.kind == "srt" and sub.unique_bodies() == ['Hello<x id="0"/><x id="1"/>there']
    sub.apply({'Hello<x id="0"/><x id="1"/>there': 'Hola<x id="0"/><x id="1"/>a todos'})
    assert sub.to_srt() == (
        "1\n00:00:01,000 --> 00:00:02,500\n<i>Hola</i>\na todos\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\n♪\n\n"
    )


# --- DeepL --------------------------------------------------------------------------


def test_batches_by_count_and_size() -> None:
    assert [len(b) for b in batches(["a"] * 120)] == [50, 50, 20]
    big = ["x" * 50_000] * 5
    assert [len(b) for b in batches(big)] == [2, 2, 1]


async def test_deepl_request_and_real_responses() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        assert req.headers["Authorization"] == "DeepL-Auth-Key k:fx"
        if req.url.path == "/v2/usage":
            return httpx.Response(200, json=USAGE)
        return httpx.Response(200, json=TRANSLATE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        d = DeepL(c, "k:fx")
        lines = ["I had never been in love before Rikka,", "a", "b"]
        got = await d.translate(lines, "Love, Chunibyo & Other Delusions")
        assert got[0] == "Nunca me había enamorado antes de conocer a Rikka,"
        assert got[1] == '¡No puedes hacer esto!<x id="0"/>Shichimiya y yo.'
        assert await d.usage() == Usage(81, 1_000_000)
    assert seen[0].url.host == "api-free.deepl.com"
    body = json.loads(seen[0].content)
    assert body["context"] == "Love, Chunibyo &amp; Other Delusions"  # también se parsea como XML
    assert (body["source_lang"], body["target_lang"], body["tag_handling"]) == ("EN", "ES", "xml")
    assert body["split_sentences"] == "0"


async def test_deepl_quota_and_line_count_errors() -> None:
    from app.subs.translate import TranslateError

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(456, text="Quota exceeded"))
    ) as c:
        with pytest.raises(QuotaExceeded):
            await DeepL(c, "k").translate(["hi"], "")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=TRANSLATE))
    ) as c:
        with pytest.raises(TranslateError):  # devuelve 3 líneas para 1
            await DeepL(c, "k").translate(["hi"], "")


# --- servicio y crédito ---------------------------------------------------------------


async def test_service_translates_once_and_reports_spent(tmp_path) -> None:
    ref = tmp_path / "ref.ass"
    ref.write_text(ASS, encoding="utf-8")
    fake = FakeTranslator()
    svc = TranslationService(fake)
    out = await svc.translate_file(ref, tmp_path, "ctx")
    assert out == tmp_path / "translated.fake.srt" and out.exists()
    assert (tmp_path / "translated.fake.ass").exists()
    assert "ES[Shichimiya?]" in out.read_text("utf-8")
    assert svc.usage == Usage(fake.used, 1000)
    assert await svc.translate_file(ref, tmp_path, "ctx") == out
    assert len(fake.calls) == 1  # la segunda vez sale del disco


async def test_service_skips_without_credit(tmp_path, caplog) -> None:
    ref = tmp_path / "ref.ass"
    ref.write_text(ASS, encoding="utf-8")
    fake = FakeTranslator(used=950, limit=1000)  # quedan 50 < estimado + 10 %
    svc = TranslationService(fake)
    with caplog.at_level(logging.WARNING):
        assert await svc.translate_file(ref, tmp_path, "ctx") is None
    assert fake.calls == [] and "no hay crédito" in caplog.text


async def test_low_credit_warning_once_and_rearmed(caplog) -> None:
    fake = FakeTranslator(used=950, limit=1000)
    svc = TranslationService(fake, warn_pct=10)
    with caplog.at_level(logging.WARNING):
        await svc.refresh()
        await svc.refresh()
        assert caplog.text.count("queda el 5.0 %") == 1
        fake.used = 100
        await svc.refresh()  # vuelve a estar por encima: se rearma
        fake.used = 960
        await svc.refresh()
    assert caplog.text.count("queda el") == 2
    assert svc.has_credit
    fake.used = 1000
    await svc.refresh()
    assert not svc.has_credit


# --- gestor y endpoints ------------------------------------------------------------------


class Fake(ts.FakeAPIs):
    """OpenSubtitles con un sub humano, solo de IA o ninguno; AnimeTosho con un ASS real."""

    def __init__(self, kind: str) -> None:
        super().__init__()
        self.kind = kind

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/subtitles"):
            data = copy.deepcopy(ts.SUBS_REN)
            if self.kind == "none":
                data["data"] = []
            elif self.kind == "human":
                data["data"][0]["attributes"]["ai_translated"] = False
            return httpx.Response(200, json=data)
        if req.url.host == "storage.animetosho.org":
            import lzma

            return httpx.Response(200, content=lzma.compress(ASS.encode()))
        return super().handler(req)


def _app(monkeypatch, tmp_path, kind: str, translator=None):
    fake = Fake(kind)
    tc = ts._app_with_subs(monkeypatch, tmp_path, fake)
    c = ts._client(fake)
    tc.app.state.subs = SubsManager(
        c, ts._os(fake, c), tmp_path, TranslationService(translator or FakeTranslator())
    )
    return tc


def _labels(tc) -> list[str]:
    tc.portal.call(lambda: ts._prepare(tc.app.state.subs, "kitsu:13672:11"))
    return [s["label"] for s in tc.get("/subtitles/series/kitsu:13672:11.json").json()["subtitles"]]


@pytest.mark.usefixtures("fake_alass")
def test_subtitles_only_ai_puts_translation_first(monkeypatch, tmp_path) -> None:
    tc = _app(monkeypatch, tmp_path, "ai")
    try:
        assert _labels(tc) == ["ES (traducido de EN)", "ES sincronizado", "ES original"]
        key = f"{ts.JUDAS}_2_11"
        r = tc.get(f"/subfile/{key}/translated.srt")
        assert r.status_code == 200 and "subrip" in r.headers["content-type"]
        assert r.text.startswith("1\n00:00:03,150 --> 00:00:04,150\nES[Shichimiya?]\n")
    finally:
        tc.__exit__(None, None, None)


@pytest.mark.usefixtures("fake_alass")
def test_subtitles_with_human_sub_does_not_translate(monkeypatch, tmp_path) -> None:
    fake = FakeTranslator()
    tc = _app(monkeypatch, tmp_path, "human", fake)
    try:
        assert _labels(tc) == ["ES sincronizado", "ES original"]
        assert tc.get(f"/subfile/{ts.JUDAS}_2_11/translated.srt").status_code == 404
    finally:
        tc.__exit__(None, None, None)
    assert fake.calls == []


def test_subtitles_without_es_subs_lists_only_translation(monkeypatch, tmp_path) -> None:
    tc = _app(monkeypatch, tmp_path, "none")
    try:
        assert _labels(tc) == ["ES (traducido de EN)"]
    finally:
        tc.__exit__(None, None, None)


def test_subtitles_without_credit_not_listed(monkeypatch, tmp_path) -> None:
    tc = _app(monkeypatch, tmp_path, "none", FakeTranslator(used=1000, limit=1000))
    try:
        assert _labels(tc) == []
        assert tc.get(f"/subfile/{ts.JUDAS}_2_11/translated.srt").status_code == 404
    finally:
        tc.__exit__(None, None, None)


def test_health_reports_translation_credit(monkeypatch, tmp_path) -> None:
    tc = _app(monkeypatch, tmp_path, "none", FakeTranslator(used=81, limit=1_000_000))
    try:
        tc.portal.call(tc.app.state.subs.translation.refresh)
        h = tc.get("/health").json()
    finally:
        tc.__exit__(None, None, None)
    assert h["translator"] == "fake"
    assert (h["translate_chars_used"], h["translate_chars_left"]) == (81, 999_919)


async def test_manager_translation_waits_for_reference(tmp_path) -> None:
    fake = Fake("none")
    async with ts._client(fake) as c:
        subs = SubsManager(c, ts._os(fake, c), tmp_path, TranslationService(FakeTranslator()))
        job = subs.prepare("kitsu:13672:11", ts.META, ts.JUDAS, 11, 2, ts.URL_S2E11)
        await asyncio.wait_for(job.done.wait(), 5)
        assert job.translated and job.translated.name == "translated.fake.srt"
        # Otra apertura del mismo vídeo reutiliza el trabajo.
        assert subs.prepare("kitsu:13672:11", ts.META, ts.JUDAS, 11, 2, ts.URL_S2E11) is job


async def test_early_part_is_not_translated_twice(tmp_path) -> None:
    from app.subs.translate.service import TranslationService

    asked: list[str] = []

    class Local:
        name = "local"
        on_part = on_progress = None

        async def usage(self):  # noqa: ANN202
            return None

        async def translate(self, lines, context):  # noqa: ANN001, ANN202, ARG002
            asked.extend(lines)
            out = [f"ES {x}" for x in lines]
            self.on_part(lines, out)
            return out

    def cue(n: int) -> str:
        return f"{n}\n00:{n:02d}:00,000 --> 00:{n:02d}:02,000\nLine {'abcdefgh'[n]}\n"

    svc = TranslationService(Local(), warn_pct=10)
    out = tmp_path / "job"
    await svc.translate_part("\n".join(map(cue, range(1, 4))), 200.0, out, "")
    path, until = svc.live["job"]
    assert until == 200.0 and "ES Line b" in path.read_text()
    ref = tmp_path / "ref.srt"
    ref.write_text("\n".join(map(cue, range(1, 7))))
    done = await svc.translate_file(ref, out, "")
    assert asked == [f"Line {c}" for c in "bcdefg"]  # cada línea, una sola vez
    text = done.read_text()
    assert all(f"ES Line {c}" in text for c in "bcdefg")
    assert svc.memo == {}
