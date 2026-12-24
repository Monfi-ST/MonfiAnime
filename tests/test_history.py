"""Historial de sondeos → estimación, ❔, ranking y orden de las campañas (sin filtrar nada)."""

from app import main
from app.history import History
from app.parsing.release import parse_release
from app.probe_store import ProbeStatus
from app.ranking import rank
from tests.test_kitsu_ranking import _item
from tests.test_main import _client
from tests.test_stream_probes import HASHES, URL
from tests.test_stream_schema import StreamResponse

B, C, D, N = ProbeStatus.BLOCKED, ProbeStatus.CACHED, ProbeStatus.DEAD, ProbeStatus.NOT_CACHED


def rows(anime: str, group: str | None, source: str | None, *statuses: ProbeStatus) -> list:
    return [(f"{anime}{group}{source}{i}", anime, group, source, s) for i, s in enumerate(statuses)]


def rel(title: str):
    return parse_release(title)


TOONS = rel("[ToonsHub] Smoking Behind the Supermarket S01E09 1080p NF WEB-DL DUAL AAC2.0 H.264")
JUDAS = rel("[Judas] Super no Ura de Yani Suu Futari - S01E09 [1080p][HEVC x265 10bit][Multi-Subs]")
SUBSP = rel("[SubsPlease] Super no Ura de Yani Suu Futari - 09 (480p) [E66DFFDC].mkv")
ASUKA = rel("[AsukaRaws] Super no Ura de Yani Suu Futari - 09 (WEB-DL 1280x720 x264 AAC)")


def test_anime_rate_dominates_group_reputation() -> None:
    # Judas es fiable en otros animes, pero en este anime RD bloquea casi todo.
    hist = History(
        rows("other", "Judas", None, *[C] * 8) + rows("50040", "DKB", None, *[B] * 9), "50040"
    )
    est = hist.estimate(JUDAS)
    assert est.p_block > 0.6 and est.why.startswith("este anime 9/9")
    # En un anime nuevo, la reputación del grupo informa.
    fresh = History(rows("other", "Judas", None, *[C] * 8), "nuevo")
    assert fresh.estimate(JUDAS).p_cached > 0.6 and not fresh.estimate(JUDAS).likely_blocked


def test_smoothing_and_min_samples_for_mark() -> None:
    one = History(rows("x", "Judas", None, B), "y")
    assert one.estimate(JUDAS).p_block < 0.8 and not one.estimate(JUDAS).likely_blocked
    many = History(rows("x", "ToonsHub", "WEB-DL", *[B] * 9, C), "y")
    est = many.estimate(TOONS)
    assert est.likely_blocked and est.why == "ToonsHub WEB-DL 9/10"
    # Con pocas muestras de grupo+fuente se usa el grupo entero.
    mixed = History(
        rows("x", "ToonsHub", "WEB-DL", B, B) + rows("x", "ToonsHub", "BD", *[B] * 4), "y"
    )
    assert mixed.estimate(TOONS).why == "ToonsHub 6/6"


def test_hostile_anime_probes_atypical_first() -> None:
    hist = History(
        rows("50040", "Judas", None, *[B] * 4)
        + rows("50040", "ToonsHub", "WEB-DL", *[B] * 5)
        + rows("50040", "Erai-raws", "WEBRip", *[B] * 3),
        "50040",
    )
    assert hist.hostile
    order = sorted([TOONS, JUDAS, SUBSP, ASUKA], key=hist.atypical_key)
    # Grupos que no han fallado aquí primero; entre ellos, raws antes (y resoluciones bajas).
    assert [r.group for r in order][:2] == ["AsukaRaws", "SubsPlease"]
    assert not History(rows("50040", "Judas", None, *[B] * 9), "50040").hostile  # < 10 muestras


def _est(hist: History, pairs) -> dict:
    return {it.infohash: hist.estimate(r) for r, it in pairs}


def test_likely_blocked_below_every_unprobed_and_cached_wins() -> None:
    pairs = [
        _item("[Bad] Show - 05 [2160p][Sub Español]", 999),
        _item("[Ok] Show - 05 [480p]", 1),
        _item("[Bad] Show - 05 [1080p]", 50),
    ]
    hist = History(rows("x", "Bad", None, *[B] * 10) + rows("x", "Ok", None, C, C, C), "y")
    known = {pairs[2][1].infohash: C}  # ⚡ confirmado de un grupo "malo"
    est = {h: e for h, e in _est(hist, pairs).items() if h not in known}
    order = [(r.group, r.resolution) for r, _ in rank(pairs, known, est)]
    assert order == [("Bad", 1080), ("Ok", 480), ("Bad", 2160)]


def test_reliable_groups_rise_within_resolution() -> None:
    pairs = [_item("[Meh] Show - 05 [1080p]", 500), _item("[Good] Show - 05 [1080p]", 1)]
    hist = History(rows("x", "Good", None, *[C] * 6) + rows("x", "Meh", None, N, N, N, B), "y")
    assert [r.group for r, _ in rank(pairs, {}, _est(hist, pairs))] == ["Good", "Meh"]


def test_probe_order_by_cached_probability() -> None:
    pairs = [_item("[Meh] Show - 05 [1080p]", 500), _item("[Good] Show - 05 [720p]", 1)]
    hist = History(rows("x", "Good", None, *[C] * 6) + rows("x", "Meh", None, B, B, N, B), "y")
    est = _est(hist, pairs)
    ranked = rank(pairs, {}, est)
    assert [r.group for r, _ in ranked] == ["Meh", "Good"]  # en pantalla manda la resolución
    assert [r.group for r, _ in main.probe_order(ranked, hist, est)] == ["Good", "Meh"]


def test_stream_marks_likely_blocked(monkeypatch) -> None:
    with _client(monkeypatch) as c:
        monkeypatch.setattr(main.config, "HIDE_UNPLAYABLE", True)
        c.get(URL)  # guarda los nombres de los candidatos
        store = main.app.state.store
        # Todo lo sondeado de este anime ha salido bloqueado: el resto, ❔ (sin ocultarlo).
        for h in HASHES[:5]:
            store.set(h, ProbeStatus.BLOCKED)
        body = c.get(URL).json()
    StreamResponse.model_validate(body)
    streams = body["streams"]
    assert streams and HASHES[5] in streams[0]["url"]
    assert all(s["name"].startswith("❔") for s in streams)
    assert "Probablemente bloqueado en RD (este anime 5/5" in streams[0]["title"]


def test_web_dl_is_likely_blocked_even_without_history() -> None:
    new = History([], "y")
    assert new.estimate(TOONS).likely_blocked and "WEB-DL" in new.estimate(TOONS).why
    assert not new.estimate(JUDAS).likely_blocked
    # Si en este anime sí pasan, deja de estar marcado.
    ok = History(rows("y", "ToonsHub", "WEB-DL", *[C] * 6), "y")
    assert not ok.estimate(TOONS).likely_blocked


def test_probe_order_mixes_preference_and_chance() -> None:
    pairs = [_item(f"[Meh] Show - 05 [1080p][Sub Español] v{i}", 50 - i) for i in range(6)]
    pairs += [_item("[Good] Show - 05 [1080p]", 1)]
    pairs += [_item("[Erai-raws] Show - 05 [1080p WEB-DL][Sub Español]", 900)]
    hist = History(rows("x", "Good", None, *[C] * 6) + rows("x", "Meh", None, B, B, N, B), "y")
    est = _est(hist, pairs)
    got = [r.group for r, _ in main.probe_order(rank(pairs, {}, est), hist, est)]
    assert got[:3] == ["Good", "Meh", "Meh"] and got[-1] == "Erai-raws" and len(got) == len(pairs)
