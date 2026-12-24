"""App de escritorio: seguridad de las rutas, elección automática, IA local y traducción."""

import json
import time
from dataclasses import replace

import httpx
import pytest

from app import webapp
from app.ai import AIManager
from app.history import Estimate
from app.parsing.release import parse_release
from app.probe_store import ProbeStatus
from app.sources.nyaa import NyaaItem
from app.subs.translate import TranslateError
from app.subs.translate.local import LocalLLM, from_plain, to_plain
from app.subs.translate.service import TranslationService
from tests.test_main import _client
from tests.test_translate import ASS, FakeTranslator

HOST = {"host": "127.0.0.1:7000"}


# --- seguridad ------------------------------------------------------------------------


def test_index_has_token_and_no_cors(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        r = c.get("/", headers={**HOST, "origin": "http://127.0.0.1:7000"})
        assert r.status_code == 200 and webapp.TOKEN in r.text
        assert "access-control-allow-origin" not in r.headers
        evil = c.get("/", headers={"host": "evil.example:7000"})  # DNS rebinding
        assert evil.status_code == 403 and webapp.TOKEN not in evil.text
        # Lo de Stremio sigue con CORS abierto.
        assert c.get("/manifest.json").headers["access-control-allow-origin"] == "*"


def test_play_rejects_foreign_origin_and_missing_token(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        body = {"kitsu_id": "1", "ep": 1}
        r = c.post("/api/play", json=body, headers={**HOST, "x-monfi-token": "nope"})
        assert r.status_code == 403
        r = c.post(
            "/api/play",
            json=body,
            headers={**HOST, "origin": "https://evil.example", "x-monfi-token": webapp.TOKEN},
        )
        assert r.status_code == 403
        r = c.post("/api/ai/close", content=json.dumps({"token": "x"}), headers=HOST)
        assert r.status_code == 403


def test_ai_open_ping_close(monkeypatch, tmp_path) -> None:
    with _client(monkeypatch) as c:
        ai = c.app.state.ai
        ai.exe = tmp_path / "no-existe.exe"
        h = {**HOST, "origin": "http://127.0.0.1:7000", "x-monfi-token": webapp.TOKEN}
        assert c.post("/api/ai/open", json={}, headers=h).json()["available"] is False
        assert ai.app_open
        r = c.post("/api/ai/close", content=json.dumps({"token": webapp.TOKEN}), headers=HOST)
        assert r.status_code == 200
        ai.app_ping -= 20
        assert not ai.app_open


# --- elección automática ---------------------------------------------------------------


def _item(title: str, h: str) -> NyaaItem:
    return NyaaItem(title, h * 40, 1 << 30, 10, 0, "1_2", "u", False)


class R:
    def __init__(self, pairs, statuses=None, estimates=None, no_es=()):
        self.ranked = pairs
        self.statuses = statuses or {}
        self.estimates = estimates or {}
        self.no_es = set(no_es)
        self.via_tb = set()


def test_play_order_prefers_es_1080_then_1080_then_es() -> None:
    p = {
        "es720": (parse_release("[A] Show - 01 [720p] [Español]"), _item("a", "a")),
        "en1080": (parse_release("[B] Show - 01 (1080p)"), _item("b", "b")),
        "es1080": (parse_release("[C] Show - 01 [1080p] [Sub Español]"), _item("c", "c")),
        "blocked": (parse_release("[D] Show - 01 [1080p] [Español]"), _item("d", "d")),
        "likely": (parse_release("[E] Show - 01 [1080p] [Español]"), _item("e", "e")),
    }
    st = {"a" * 40: ProbeStatus.CACHED, "b" * 40: ProbeStatus.CACHED, "d" * 40: ProbeStatus.BLOCKED}
    est = {"e" * 40: Estimate(0.95, 0.0, True, "x")}
    order = webapp.play_order(R(list(p.values()), st, est))
    got = [it.infohash[0] for _, it, _ in order]
    # c (ES 1080, sin sondear) > b (1080 ⚡, se traduce) > a (ES 720 ⚡); nunca d ni e.
    assert got == ["c", "b", "a"]
    assert [known for *_, known in order] == [False, True, True]
    # Si b solo trae subs ingleses de carteles (la IA no puede), baja detrás de a.
    order = webapp.play_order(R(list(p.values()), st, est), untranslatable={"b" * 40})
    assert [it.infohash[0] for _, it, _ in order] == ["c", "a", "b"]


def test_list_ready_first_and_then_your_options() -> None:
    names = {
        "a": "[A] Show - 01 [1080p][Español]",  # bloqueado
        "b": "[B] Show - 01 [1080p]",
        "c": "[C] Show - 01 [720p][Español]",
        "d": "[D] Show - 01 [1080p][Español]",  # sin comprobar
        "e": "Шоу / Show [01 из 12] WEBRip 1080p",
        "f": "Show S01E01 1080p WEB H264-SUGOI",
    }
    p = [(parse_release(t), _item(t, k)) for k, t in names.items()]
    st = {k * 40: ProbeStatus.CACHED for k in "bcef"} | {"a" * 40: ProbeStatus.BLOCKED}
    got = [it.infohash[0] for _, it in webapp.list_order(R(p, st), webapp.DEFAULTS)]
    assert got == ["b", "f", "c", "e", "d", "a"]
    assert [x[1].infohash[0] for x in webapp.play_order(R(p, st))] == ["d", "b", "f", "c", "e"]


def test_language_guess() -> None:
    def lang(t: str, **kw) -> str:
        return webapp.language(parse_release(t), replace(_item(t, "a"), **kw))

    assert lang("[SubsPlease] Show - 01 (1080p)") == "en"
    assert lang("[Erai-raws] Show - 01 [1080p][MultiSub]") == "multi"
    assert lang("[NanakoRaws] Show S2 - 02 (CBC TV 1080p HEVC AAC)") == "other"
    assert lang("Show S02E02 MULTi 1080p WEB x264-X (VF, FRENCH, VOSTFR)") == "other"
    assert lang("Show S02E02 MULTi 1080p WEB x264-X (VF, FRENCH)", subs=("en", "fr")) == "en"
    assert lang("The.Show.S02E02.1080p.ENG.ITA.JAP.H264-TBK") == "en"


# --- IA local ----------------------------------------------------------------------


def test_ai_stops_when_app_closes_and_after_idle(tmp_path) -> None:
    ai = AIManager(exe=tmp_path / "x.exe", idle_s=100, pid_file=tmp_path / "pid")
    stopped = []
    ai.stop = lambda why="": stopped.append(why)  # type: ignore[method-assign]

    class P:
        def poll(self):
            return None

    ai.proc = P()
    ai.ping()
    ai.last_used = time.monotonic()
    ai.tick()
    assert stopped == []  # app abierta
    ai.app_closed()
    ai.tick()
    assert stopped == []  # unos segundos de margen (recargar la página no la apaga)
    ai.app_ping -= 20
    ai.tick()
    assert stopped == ["sin uso"]  # cerrada de verdad: se apaga sin esperar los minutos
    stopped.clear()
    ai.last_used = time.monotonic()
    ai.tick()
    assert stopped == []  # sin app: espera los minutos de cortesía
    ai.last_used -= 200
    ai.busy = 1
    ai.tick()
    assert stopped == []  # traduciendo: no se apaga
    ai.busy = 0
    ai.tick()
    assert stopped == ["sin uso"]


def test_marks_roundtrip() -> None:
    xml = 'Tu <x id="0"/>otro<x id="1"/> yo &amp; tú'
    assert to_plain(xml) == "Tu ⟨0⟩otro⟨1⟩ yo & tú"
    assert from_plain(to_plain(xml)) == xml


class FakeAI:
    url = "http://ollama"
    model = "m"
    available = True
    busy = 0
    last_used = 0.0

    async def ensure(self, client):
        pass


async def test_local_llm_batches_and_splits_on_bad_count() -> None:
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        lines = json.loads(body["messages"][1]["content"])["lines"]
        seen.append(len(lines))
        assert body["format"]["properties"]["lines"]["minItems"] == len(lines)
        out = ["ES:" + x for x in lines]
        if len(lines) == 4:  # el lote de 4 vuelve mal → se parte en dos
            out = out[:3]
        return httpx.Response(200, json={"message": {"content": json.dumps({"lines": out})}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        llm = LocalLLM(c, FakeAI(), batch=4, parallel=2)
        prog = []
        llm.on_progress = lambda d, t: prog.append((d, t))
        got = await llm.translate([f'l{i} <x id="0"/>x' for i in range(6)], "ctx")
    assert got == [f'ES:l{i} <x id="0"/>x' for i in range(6)]
    assert seen.count(4) == 2 and 2 in seen  # 4 (mal) ×2, luego 2+2, y el lote de 2
    assert prog[-1] == (6, 6)


async def test_service_falls_back_to_next_backend(tmp_path) -> None:
    ref = tmp_path / "ref.ass"
    ref.write_text(ASS, encoding="utf-8")

    class Broken:
        name = "local"

        async def translate(self, lines, context):
            raise TranslateError("sin GPU")

        async def usage(self):
            return None

    deepl = FakeTranslator()
    deepl.name = "deepl"
    svc = TranslationService([Broken(), deepl])
    assert svc.has_credit and svc.name == "local+deepl"
    out = await svc.translate_file(ref, tmp_path, "ctx")
    assert out == tmp_path / "translated.deepl.srt"
    assert svc.cached(tmp_path) == out


@pytest.mark.parametrize("path", ["/", "/api/play", "/app/app.js"])
def test_is_app_path(path) -> None:
    assert webapp.is_app_path(path) and not webapp.is_app_path("/stream/x.json")


# --- opciones y asistente --------------------------------------------------------------


def test_play_order_includes_4k_and_respects_max_res_and_priority() -> None:
    p = [
        (parse_release("[A] Show - 01 (1080p) [Español]"), _item("a", "a")),
        (parse_release("[B] Show - 01 [2160p] [4K]"), _item("b", "b")),
        (parse_release("[C] Show - 01 [2160p] [Sub Español]"), _item("c", "c")),
    ]
    st = {h * 40: ProbeStatus.CACHED for h in "abc"}
    got = lambda prefs: [it.infohash[0] for _, it, _ in webapp.play_order(R(p, st), prefs)]  # noqa: E731
    assert got({}) == ["c", "a", "b"]  # español en buena calidad (4K primero), luego sin ES
    assert got({"priority": "quality"}) == ["c", "b", "a"]  # máxima resolución primero
    assert got({"max_res": 1080}) == ["a"]  # nada por encima de 1080p


def test_settings_validation_and_translator_order(tmp_path) -> None:
    from app.settings import Settings, translator_order

    s = Settings(tmp_path / "s.json")
    s.update({"max_res": 720, "min_res": 1080, "priority": "nope", "packs": 0, "x": 1})
    assert s["max_res"] == 720 and s["min_res"] == 720  # mínima no puede pasar de la máxima
    assert s["priority"] == "es" and s["packs"] is False and "x" not in s.data
    assert Settings(tmp_path / "s.json")["max_res"] == 720  # persiste

    class T:
        def __init__(self, name):
            self.name = name

    local, deepl = T("local"), T("deepl")
    assert translator_order("auto", [deepl, local]) == [local, deepl]
    assert translator_order("deepl", [deepl, local]) == [deepl]
    assert translator_order("off", [deepl, local]) == []


def test_update_env_keeps_other_lines(tmp_path) -> None:
    from app.setup import update_env

    env = tmp_path / ".env"
    env.write_text("# comentario\nRD_TOKEN=viejo\nOTRA=1\n", "utf-8")
    update_env(env, {"RD_TOKEN": "nuevo", "MPV_PATH": r"C:\mpv\mpv.exe"})
    lines = env.read_text("utf-8").splitlines()
    assert lines == ["# comentario", "RD_TOKEN=nuevo", "OTRA=1", r"MPV_PATH=C:\mpv\mpv.exe"]


def test_model_for_vram() -> None:
    from app.setup import model_for

    assert model_for(16311) == "gemma4:12b"
    assert model_for(8192) == "gemma4:e4b"
    assert model_for(4096) is None


def test_setup_save_requires_token(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        r = c.post("/api/setup/save", json={"rd_token": "x"}, headers=HOST)
        assert r.status_code == 403


def test_setup_test_saved_key_without_one(monkeypatch) -> None:
    # "Comprobar" con el campo vacío prueba la clave guardada; si no hay, lo dice.
    monkeypatch.delenv("DEEPL_API_KEY", raising=False)
    with _client(monkeypatch) as c:
        h = {**HOST, "origin": "http://127.0.0.1:7000", "x-monfi-token": webapp.TOKEN}
        r = c.post("/api/setup/test", json={"service": "deepl", "saved": True}, headers=h)
        assert r.json() == {"ok": False, "error": "No hay ninguna guardada"}


# --- descubrir (AniList) y seguir viendo ----------------------------------------------


def test_current_season_follows_japanese_cours() -> None:
    from datetime import date

    from app.discover import current_season

    assert current_season(date(2026, 12, 15)) == ("FALL", 2026)
    assert current_season(date(2026, 1, 3)) == ("WINTER", 2026)
    assert current_season(date(2026, 4, 1)) == ("SPRING", 2026)
    assert current_season(date(2026, 10, 1)) == ("FALL", 2026)


def test_discover_card_mapping() -> None:
    from app.discover import build_query, card

    m = {
        "id": 5,
        "title": {"romaji": "Sousou no Frieren", "english": "Frieren"},
        "coverImage": {"extraLarge": "xl.jpg", "large": "l.jpg", "color": "#fff"},
        "averageScore": 91,
        "format": "TV",
        "episodes": None,
        "nextAiringEpisode": {"episode": 7},
    }
    c = card(m)
    assert c["anilist"] == 5 and c["title"] == "Sousou no Frieren" and c["poster"] == "xl.jpg"
    assert c["airing"] == 7 and c["format"] == "TV" and c["score"] == 91
    q, info = build_query()
    assert "season:" in q and "g_action:" in q and info["season"] in q


def test_history_remove(monkeypatch, tmp_path) -> None:
    with _client(monkeypatch) as c:
        h = webapp.History(tmp_path / "h.json")
        c.app.state.history = h
        h.save("1", {"id": "1", "title": "A", "ep": 2})
        h.save("2", {"id": "2", "title": "B", "ep": 1})
        hdr = {**HOST, "origin": "http://127.0.0.1:7000"}
        assert c.post("/api/history/remove", json={"kitsu_id": "1"}, headers=hdr).status_code == 403
        r = c.post(
            "/api/history/remove",
            json={"kitsu_id": "1"},
            headers={**hdr, "x-monfi-token": webapp.TOKEN},
        )
        assert [e["id"] for e in r.json()["items"]] == ["2"]


def test_install_profile_overlays_monfi_settings(tmp_path, monkeypatch) -> None:
    import io
    import zipfile

    from app import config, player, setup

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mpv-anime-build-1.9.5/mpv.conf", "upstream")
        z.writestr("mpv-anime-build-1.9.5/shaders/a.glsl", "x")
        z.writestr("mpv-anime-build-1.9.5/screenshots/s.jpg", "x")
    dest = tmp_path / "cfg"
    assert setup.install_profile(buf.getvalue(), dest) > 2
    assert (dest / "shaders" / "a.glsl").exists() and not (dest / "screenshots").exists()
    assert (dest / "mpv.conf").read_text() != "upstream"  # gana el de MonfiAnime
    assert (dest / "scripts" / "monfi-subs-memory.lua").exists()
    assert "anime_mode=on" in (dest / "script-opts" / "anime-mode.conf").read_text()

    monkeypatch.setattr(config, "MPV_CONFIG_DIR", dest)
    exe = tmp_path / "bin" / "mpv.exe"
    exe.parent.mkdir()
    assert player.own_config_dir(exe) == dest
    (exe.parent / "portable_config").mkdir()  # con perfil instalado gana el de MonfiAnime
    assert player.own_config_dir(exe) == dest


def test_restart_requires_token(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        assert c.post("/api/restart", json={}, headers=HOST).status_code == 403


def test_find_mpv_program_files(tmp_path, monkeypatch) -> None:
    from app import config

    exe = tmp_path / "MPV Player" / "mpv.exe"
    exe.parent.mkdir()
    exe.write_text("")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(config, "ROOT", tmp_path / "nada")
    assert config._find_mpv() == str(exe)


async def test_ai_uses_installed_model_when_configured_one_is_missing(tmp_path) -> None:
    ai = AIManager(exe=tmp_path / "ollama.exe", model="gemma4:12b")

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "gemma4:e4b"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        await ai.resolve_model(c)
    assert ai.model == "gemma4:e4b"


async def test_ai_says_why_it_fails(tmp_path, monkeypatch) -> None:
    models: list = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/generate":
            return httpx.Response(500, json={"error": "model requires more system memory"})
        return httpx.Response(200, json={"models": models})

    monkeypatch.setattr("app.setup.gpu", dict)
    ai = AIManager(exe=tmp_path / "ollama.exe", model="gemma4:12b")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        await ai.warm(c)
        assert ai.state == "missing" and "terminar" in ai.info()["why"]
        models.append({"name": "gemma4:12b"})
        await ai.warm(c)
        assert ai.state == "error" and "memory" in ai.info()["why"]


async def test_ai_install_survives_a_restart(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    from app import setup

    pending, exe = tmp_path / "ai-install.json", tmp_path / "ollama.exe"
    exe.write_text("")
    monkeypatch.setattr(setup, "AI_PENDING", pending)
    monkeypatch.setattr(setup, "jobs", {})
    monkeypatch.setattr(setup, "RETRIES", 1)
    monkeypatch.setattr(setup.config, "OLLAMA_EXE", exe)
    monkeypatch.setattr(setup.config, "ROOT", tmp_path)
    monkeypatch.setattr(setup.config, "OLLAMA_MODEL", "x")
    monkeypatch.setattr("app.setup.gpu", dict)
    pulled = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pull":
            pulled.append(req.content)
            if len(pulled) == 1:
                raise httpx.ReadError("se corta")
            return httpx.Response(200, text='{"status": "success"}\n')
        return httpx.Response(200, json={"models": [{"name": "gemma4:e4b"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        app_ = SimpleNamespace(state=SimpleNamespace(http=c, ai=AIManager(exe=exe)))
        await setup.resume_ai(app_)
        assert pulled == []  # nada a medias, nada que hacer
        await setup._install_ai(app_, "gemma4:e4b")
        assert pending.exists() and setup.jobs["ai"]["state"] == "error"
        await setup.resume_ai(app_)
        assert not pending.exists() and setup.jobs["ai"]["state"] == "done"
        assert app_.state.ai.model == "gemma4:e4b"
        setup.jobs["ai"] = {"state": "running", "step": "Bajando", "pct": 40}
        info = setup.ai_info(app_)
        assert info["state"] == "installing" and info["pct"] == 40


async def test_prefetch_next_prepares_same_release(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from app import main as core

    def pair(title: str, h: str) -> tuple:
        return (parse_release(title), NyaaItem(title, h * 40, 1, 10, 0, "1_2", "", False), True)

    order = [pair("[A] Show - 03 [1080p]", "a"), pair("[B] Show - 03 [1080p]", "b")]
    monkeypatch.setattr(webapp, "play_order", lambda r, prefs, *a: order)

    async def ranked(app_, meta, ep):  # noqa: ANN001, ARG001
        return SimpleNamespace(ranked=[], statuses={})

    async def resolve(app_, h, ep, s):  # noqa: ANN001, ARG001
        return f"https://cdn/{h[:1]}/{ep}"

    prepared = []
    monkeypatch.setattr(core, "ranked_for", ranked)
    monkeypatch.setattr(core, "_resolve_any", resolve)
    monkeypatch.setattr(core, "_prepare_subs", lambda *a, **k: prepared.append(a[1:4]))
    store = SimpleNamespace(
        release=lambda h: ("x", "[B] Show - 02 [1080p]"), get_many=lambda hs: {}
    )
    app_ = SimpleNamespace(state=SimpleNamespace(store=store, settings=webapp.Settings()))
    meta = SimpleNamespace(episode_count=12, season=1)
    job = SimpleNamespace(done=asyncio.Event())
    job.done.set()
    webapp._prefetched.clear()
    await webapp.prefetch_next(app_, meta, "99", 2, "c" * 40, job)
    assert prepared == [("kitsu:99:3", "b" * 40, 3)]
    assert webapp._prefetched[("99", 3)] == "b" * 40


async def test_feed_subs_resumes_mpv_when_translation_is_ready(tmp_path) -> None:
    import asyncio
    from types import SimpleNamespace

    calls: list = []

    class FakePlayer:
        async def osd(self, text, ms=0):  # noqa: ANN001, ARG002
            calls.append(("osd", text))

        async def is_paused(self) -> bool:
            return True

        async def resume(self) -> None:
            calls.append(("resume",))

        async def add_sub(self, path, label):  # noqa: ANN001
            calls.append(("sub", label))
            return True

    srt = tmp_path / "t.srt"
    srt.write_text("x")
    job = SimpleNamespace(
        key="k", searched=asyncio.Event(), translate_done=asyncio.Event(),
        candidates=[], translated=None,
    )  # fmt: skip
    job.searched.set()
    subs = SimpleNamespace(
        offers_embedded=lambda j: False, offers_translation=lambda j: True,
        translation=SimpleNamespace(progress={"k": (5, 10)}, live={}),
    )  # fmt: skip
    st = webapp.PlayState(id=1, paused=True)
    app_ = SimpleNamespace(state=SimpleNamespace(subs=subs, player=FakePlayer(), play=st))

    async def finish() -> None:
        await asyncio.sleep(0.1)
        job.translated = srt
        job.translate_done.set()

    await asyncio.gather(webapp.feed_subs(app_, st, job), finish())
    assert ("sub", "Español (IA)") in calls
    assert calls[-1] == ("resume",) or ("resume",) in calls
    assert any("50 %" in c[1] for c in calls if c[0] == "osd")
    assert st.paused is False


def test_play_order_spanish_audio_first() -> None:
    from dataclasses import replace

    dub = replace(_item("d", "d"), audio=("ja", "es-es"))
    p = [
        (parse_release("[A] Show - 01 (1080p) [Español]"), _item("a", "a")),
        (parse_release("[D] Show - 01 (720p)"), dub),
    ]
    st = {h * 40: ProbeStatus.CACHED for h in "ad"}
    got = lambda prefs: [it.infohash[0] for _, it, _ in webapp.play_order(R(p, st), prefs)]  # noqa: E731
    assert got({}) == ["a", "d"]
    assert got({"audio_es": True}) == ["d", "a"]


async def test_live_translation_starts_early_and_completes(tmp_path) -> None:
    import asyncio
    from types import SimpleNamespace

    calls: list = []

    class FakePlayer:
        async def osd(self, text, ms=0):  # noqa: ANN001, ARG002
            pass

        async def is_paused(self) -> bool:
            return True

        async def resume(self) -> None:
            calls.append("resume")

        async def add_sub(self, path, label):  # noqa: ANN001, ARG002
            calls.append(("add", path.read_text()))
            return True

        async def reload_sub(self, path) -> bool:  # noqa: ANN001
            calls.append(("reload", path.read_text()))
            return True

    live, full = tmp_path / "live.srt", tmp_path / "full.srt"
    live.write_text("medio")
    full.write_text("entero")
    job = SimpleNamespace(key="k", searched=asyncio.Event(), translate_done=asyncio.Event(),
                          candidates=[], translated=None)  # fmt: skip
    job.searched.set()
    tr = SimpleNamespace(progress={}, live={"k": (live, 100.0)})
    subs = SimpleNamespace(
        offers_embedded=lambda j: False, offers_translation=lambda j: True, translation=tr
    )
    st = webapp.PlayState(id=1, paused=True, start=60)
    app_ = SimpleNamespace(state=SimpleNamespace(subs=subs, player=FakePlayer(), play=st))

    async def progress() -> None:
        await asyncio.sleep(0.7)
        assert calls == []  # reanudas en el 1:00 y solo llega al 1:40: aún no
        tr.live["k"] = (live, 400.0)
        await asyncio.sleep(1)
        assert calls == [("add", "medio"), "resume"]
        job.translated = full
        job.translate_done.set()

    await asyncio.gather(webapp.feed_subs(app_, st, job), progress())
    assert calls[-1] == ("reload", "entero")
    assert st.subs == "translated"


async def test_watch_next_plays_in_same_window(monkeypatch) -> None:
    from types import SimpleNamespace

    class FakePlayer:
        running = True
        offered = None

        async def offer_next(self, ep, auto):  # noqa: ANN001
            self.offered = (ep, auto)

        async def wants_next(self) -> bool:
            return self.offered is not None

    async def nosleep(s) -> None:  # noqa: ANN001, ARG001
        return None

    played = []

    async def play(app_, st, kid, ep, chosen, from_start=False, same_window=False):  # noqa: ANN001
        played.append((st.id, kid, ep, same_window))
        return {"ok": True}

    monkeypatch.setattr(webapp, "_play", play)
    monkeypatch.setattr(webapp.asyncio, "sleep", nosleep)
    monkeypatch.setitem(webapp._prefetched, ("9", 3), "h" * 40)
    player, st = FakePlayer(), webapp.PlayState(id=4)
    prefs = webapp.Settings()
    prefs.data["auto_next"] = False
    app_ = SimpleNamespace(state=SimpleNamespace(player=player, play=st, settings=prefs))
    await webapp.watch_next(app_, st, "9", 2)
    assert player.offered == (3, False)
    assert played == [(5, "9", 3, True)]
    assert app_.state.play.id == 5
