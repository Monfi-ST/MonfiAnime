import json
from pathlib import Path

import pytest

from app.parsing.release import SubsEs, matches, parse_release, season_from_title

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "titles.json").read_text("utf-8"))
SUBS = {"none": SubsEs.NONE, "multi": SubsEs.MULTI, "es": SubsEs.EXPLICIT}


@pytest.mark.parametrize("fx", FIXTURES, ids=[f["title"][:60] for f in FIXTURES])
def test_parse_fixture(fx: dict) -> None:
    rel = parse_release(fx["title"], frozenset(fx.get("known", [])))
    assert rel.group == fx["group"]
    assert sorted(rel.seasons) == fx["seasons"]
    assert [list(r) for r in rel.episodes] == fx["episodes"]
    assert rel.resolution == fx["res"]
    assert rel.subs_es == SUBS[fx["subs"]]
    assert rel.is_special == fx.get("special", False)
    assert rel.is_movie == fx.get("movie", False)
    assert rel.is_junk == fx.get("junk", False)
    if "version" in fx:
        assert rel.version == fx["version"]


@pytest.mark.parametrize(
    ("title", "ep", "season", "known", "expected"),
    [
        # Episodio exacto
        ("[Greek-Nakama] Sousou no Frieren S2 - 05 [1080p][44786BE6].mkv", 5, 2, (), True),
        ("[Greek-Nakama] Sousou no Frieren S2 - 07 [1080p][053C4F2B].mkv", 5, 2, (), False),
        # Temporada distinta a la pedida
        ("[Greek-Nakama] Sousou no Frieren S2 - 05 [1080p][44786BE6].mkv", 5, 1, (), False),
        ("[SubsPlease] Sousou no Frieren - 05 (1080p) [ABCDEF12].mkv", 5, 2, (), False),
        ("[SubsPlease] Sousou no Frieren - 05 (1080p) [ABCDEF12].mkv", 5, 1, (), True),
        # Batches y packs
        ("[SubsPlease] Oshi no Ko S3 (01-11) (1080p) [Batch]", 7, 3, (), True),
        ("[SubsPlease] Oshi no Ko S3 (01-11) (1080p) [Batch]", 12, 3, (), False),
        (
            "[Kakumei Subs] Sousou no Frieren - S02  [1080p WEB HEVC E-AC-3] [Sub. Español]",
            5,
            2,
            (),
            True,
        ),
        (
            "[Xspitfire911] Mob Psycho 100 S01 > S03 BDRIP 1080p X265 10bit VOSTFR",
            4,
            2,
            (100,),
            True,
        ),
        ("[MTBB] Mob Psycho 100 S1 (BD 1080p)", 4, 2, (100,), False),
        (
            "[Anime Time] 86 (Eighty Six) [BD] [Dual Audio][1080p][Multi Sub] [Batch]",
            5,
            1,
            (86,),
            True,
        ),
        (
            "[Anime Time] 86 (Eighty Six) [BD] [Dual Audio][1080p][Multi Sub] [Batch]",
            5,
            2,
            (86,),
            False,
        ),
        # Números del título no son episodios
        (
            "[Naruto-Kun.Hu] Kaijuu No. 8 - Narumi no Heijitsu - 04 [1080p].mkv",
            8,
            None,
            (8,),
            False,
        ),
        ("[Naruto-Kun.Hu] Kaijuu No. 8 - Narumi no Heijitsu - 04 [1080p].mkv", 4, None, (8,), True),
        # Episodio absoluto
        ("[Erai-raws] One Piece - 1100 [1080p][HEVC][Multiple Subtitle] [SPA]", 1100, 1, (), True),
        (
            "[ToonsHub] One Piece - Saga 15 - Egghead S01E1100 1080p ADN WEB-DL x264",
            1100,
            1,
            (),
            True,
        ),
        (
            "[ToonsHub] One Piece - Saga 15 - Egghead S01E1100 1080p ADN WEB-DL x264",
            15,
            1,
            (),
            False,
        ),
        # Especiales S00 nunca cuentan como episodio normal
        ("[ToonsHub] Kaiju No 8 S00E07 The Coworkers' Bonds 1080p BILI WEB-DL", 7, 1, (8,), False),
        # Temporada desconocida: no filtra
        (
            "[WZF]Mob_Psycho_100_III_-_01~12[HD][X264-AAC][1920x1080][Sub_Esp][MP4]",
            3,
            None,
            (100,),
            True,
        ),
        # Basura
        ("[A2p] Solo Leveling -Beyond the System- Concept PV (WEB 1080p) v2", 1, 1, (), False),
        # Películas
        ("[SubsPlease] Chainsaw Man Movie - Reze-hen (1080p) [0066A2DD].mkv", None, None, (), True),
        ("[Judas] Chuunibyou Movie 01.mkv", 1, 1, (), False),
        (
            "[PHTMini] Chainsaw Man - S01 (BD 1080p AV1 Opus 2.0) (Multi-Audio)",
            None,
            None,
            (),
            False,
        ),
    ],
)
def test_matches(
    title: str, ep: int | None, season: int | None, known: tuple, expected: bool
) -> None:
    assert matches(parse_release(title, frozenset(known)), ep, season) is expected


@pytest.mark.parametrize(
    ("title", "season"),
    [
        ("Sousou no Frieren", None),
        ("Sousou no Frieren 2nd Season", 2),
        ("Frieren: Beyond Journey's End Season 2", 2),
        ("Oshi no Ko 3rd Season", 3),
        ("86 Eighty-Six", None),
    ],
)
def test_season_from_title(title: str, season: int | None) -> None:
    assert season_from_title(title) == season


@pytest.mark.parametrize(
    ("title", "source"),
    [
        ("[Yameii] Frieren - S02E05 [English Dub] [CR WEB-DL 1080p H264 AAC] [0564F2F3]", "WEB-DL"),
        ("Frieren Beyond Journeys End S02E09 1080p CR WEB-DL MULTi AAC2.0 H 264-VARYG", "WEB-DL"),
        ("[Erai-raws] Sousou no Frieren 2nd Season - 05 [1080p CR WEBRip HEVC AAC]", "WEBRip"),
        ("Sousou.No.Frieren.S02E05.MULTi.1080p.WEBRiP.x265-KAF", "WEBRip"),
        ("[Kakumei Subs] Sousou no Frieren - S02  [1080p WEB HEVC E-AC-3]", "WEB"),
        ("[AUTISM] Sousou no Frieren - S01v2 (BD Remux 1080p AVC FLAC)", "BD"),
        ("86 Eighty-Six 2021 S01.CUSTOM.MULTi.1080p.BluRay.AV1-FVO", "BD"),
        ("[DB] 86 | 86 Eighty-Six (Season 1-2+Specials) [Dual Audio 10bit BD1080p]", "BD"),
        ("[SubsPlease] Super no Ura de Yani Suu Futari - 09 (720p) [1A72B379].mkv", None),
    ],
)
def test_source(title: str, source: str | None) -> None:
    assert parse_release(title).source == source


@pytest.mark.parametrize(
    ("title", "season", "ok"),
    [
        (
            "[Judas] Cyberpunk Edgerunners (Season 2) [1080p HDR][HEVC x265 10bit][Dual-Audio][Multi-Subs] (Batch)",
            2,
            True,
        ),
        ("[Judas] Cyberpunk Edgerunners - S02E01.mkv", 2, True),
        ("Cyberpunk.Edgerunners.S02E01.1080p.NF.WEB-DL.DDP5.1.H.264-VARYG", 2, True),
        ("[TSDM] Cyberpunk Edgerunners II - 01 [1080p]", 2, True),
        ("Cyberpunk Edgerunners II S01E01 1080p", 2, True),
        ("[SubsPlease] Cyberpunk Edgerunners - 01 (1080p)", 2, False),
        ("Overlord II - 05 [1080p]", 1, False),
    ],
)
def test_roman_numeral_is_season(title: str, season: int, ok: bool) -> None:
    assert matches(parse_release(title), 1 if "05" not in title else 5, season) is ok


def test_roman_numeral_not_season_in_movie_title() -> None:
    rel = parse_release("Final Fantasy VII Advent Children [1080p]")
    assert not rel.seasons


def test_audio_only_pack_is_junk() -> None:
    t = "[Trix] Cyberpunk Edgerunners S02 - Individual Audio Language Tracks [Opus5.1] (Multi-Audio)"
    assert parse_release(t).is_junk
    assert not parse_release("[VARYG] Cyberpunk Edgerunners S02 1080p MULTi Audio").is_junk
