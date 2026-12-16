"""Que no se cuelen otras entradas de la franquicia (secuelas con nombre, spin-offs,
películas, especiales). Caso real: Chuunibyou demo Koi ga Shitai! (kitsu 7160)."""

import json
from pathlib import Path

import pytest

from app.meta.kitsu import AnimeMeta, sibling_markers
from app.parsing.release import is_other_entry, matches, parse_release

SEARCH = json.loads(
    (Path(__file__).parent / "fixtures" / "kitsu_chuunibyou_search.json").read_text("utf-8")
)["data"]
S1 = AnimeMeta(
    "7160",
    ("Chuunibyou demo Koi ga Shitai!", "Love, Chunibyo & Other Delusions!"),
    1,
    12,
    "TV",
)
REN = AnimeMeta(
    "7705",
    ("Chuunibyou demo Koi ga Shitai! Ren", "Love, Chunibyo & Other Delusions!: Heart Throb"),
    1,
    12,
    "TV",
)


def accepted(meta: AnimeMeta, title: str, ep: int = 2) -> bool:
    rel = parse_release(title, meta.known_numbers)
    return matches(rel, ep, meta.season) and not is_other_entry(rel, sibling_markers(meta, SEARCH))


@pytest.mark.parametrize(
    "title",
    [
        "[HorribleSubs] Chuunibyou demo Koi ga Shitai! Ren - 02 [1080p].mkv",
        "[Commie] Chuunibyou Demo Koi ga Shitai! Ren - 02 [FC0586C1].mkv",
        "[Haru-Raws] Chuunibyou demo Koi ga Shitai! Ren #02 (MX 1280x720 x264 AAC).mp4",
        "[WZF]Chuunibyou_demo_Koi_ga_Shitai!_Ren_-_01~12[HD][X264-AAC][1280X720][Sub_Esp][MP4]",
        "[YURI] Love, Chunibyo & Other Delusions! Heart Throb (Chuunibyou demo Koi ga Shitai! Ren) (Dual Audio) [BD 1080p x264 10bit FLAC]",
        "[Diogo4D-Hattori] Chuunibyou demo Koi ga Shitai! Lite 02 [6C46C813]",
        "[UTW]_Chuunibyou_demo_Koi_ga_Shitai!_Ren_Lite_-_02_[34F0B200].mkv",
        "[UF] Chuunibyou demo Koi ga Shitai! - DEPTH OF FIELD 02 [FHD][VOSTFR]",
        "[VNF] Chuunibyou Demo Koi ga Shitai! - Depth of Field ~ Ai to Nikushimi Gekijou 02 (Sub Español).mkv",
        "[Oni-Sigh] Chuunibyou demo Koi ga Shitai! Special - 02 [1080p][EEEDA74F].mkv",
        "Chuunibyou demo Koi ga Shitai! Take On Me 2018 720p BluRay x264 AAC-Shiniori",
        "[Erai-raws] Eiga Chuunibyou demo Koi ga Shitai! Take on Me - Movie [1080p] [ENG]",
        "[ReinForce] Takanashi Rikka Kai ~Gekijouban Chuunibyou demo Koi ga Shitai!~ (BDRip 1920x1080 x264 FLAC)",
        "[uba] Love, Chunibyo & Other Delusions! Rikka Version (2013) (BD Remux 1080p AVC FLAC 5.1) [Dual-Audio]",
        "[Exiled-Destiny] Love, Chunibyo and Other Delusions Take On Me (Movie) [Dual Audio]",
    ],
)
def test_s1_rejects_other_entries(title: str) -> None:
    assert not accepted(S1, title)


@pytest.mark.parametrize(
    "title",
    [
        "[Hybrid-Raws] Chuunibyou demo Koi ga Shitai! - 02 [BD 1080p][FLAC].mkv",
        "[YamiSora] Chuunibyou demo Koi ga Shitai! - 02.mkv",
        "[WZF]Chuunibyou_demo_Koi_ga_Shitai!_-_01~12[HD][X264-AAC][1280X720][Sub_Esp][MP4]",
        "Love Chunibyo and Other Delusions S01 1080p BluRay Opus2.0 H.265-SNEEDESiUM",
        "[Kamigami] Chuunibyou demo Koi ga Shitai! Season 01-02 [1280x720 x264 AAC Sub(Cht,Jap)]",
        "[Judas] Chuunibyou demo Koi ga Shitai! (Love, Chunibyo & Other Delusions) (Seasons 1-2 + Movies 1-2) [BD 1080p][HEVC x265]",
        "[Ohys-Raws] Chuunibyou demo Koi ga Shitai S1+S2+OVA+Gekijouban (BD 1280x720 x264 AAC) - seed",
        "Chuunibyou demo Koi ga Shitai! COMPLETE COLLECTION [Mostly Dual-Audio] [1080p] S1+S2+Lites+Specials",
        "[MTBB] Chuunibyou demo Koi ga Shitai! (BD 1080p)",
    ],
)
def test_s1_keeps_own_releases(title: str) -> None:
    assert accepted(S1, title)


def test_markers_ignore_unrelated_and_season_only_siblings() -> None:
    markers = sibling_markers(S1, SEARCH)
    assert ("ren",) in markers
    assert ("lite",) in markers
    assert all(m for m in markers)  # sin marcadores vacíos
    unrelated = [{"id": "1", "type": "anime", "attributes": {"canonicalTitle": "Haru"}}]
    assert sibling_markers(S1, unrelated) == ()
    frieren = AnimeMeta("46474", ("Sousou no Frieren",), 1, 28, "TV")
    s2 = [
        {
            "id": "49240",
            "type": "anime",
            "attributes": {"canonicalTitle": "Sousou no Frieren 2nd Season", "titles": {}},
        }
    ]
    assert sibling_markers(frieren, s2) == ()


def test_ren_entry_keeps_ren_and_rejects_ren_lite() -> None:
    assert not is_other_entry(
        parse_release("[Commie] Chuunibyou Demo Koi ga Shitai! Ren - 02 [FC0586C1].mkv"),
        sibling_markers(REN, SEARCH),
    )
    assert accepted(REN, "[Commie] Chuunibyou Demo Koi ga Shitai! Ren - 02 [FC0586C1].mkv") is True
    assert not accepted(REN, "[UTW]_Chuunibyou_demo_Koi_ga_Shitai!_Ren_Lite_-_02_[34F0B200].mkv")


def test_group_name_is_not_a_marker() -> None:
    rel = parse_release("[Ren-Subs] Chuunibyou demo Koi ga Shitai! - 02 [720p].mkv")
    assert not is_other_entry(rel, (("ren",),))


@pytest.mark.parametrize(
    ("title", "episodes"),
    [
        ("[AiCaps]_Show_-_05_[02-06_00-30-00]_(TOKYO_MX_1440x1080_MPEG2_TS)", [[5, 5]]),
        ("[Nozomi] Chuunibyou demo Koi ga Shitai BD Vols. 01 and 02", []),
        (
            "[Final8]Chuunibyou demo Koi ga Shitai! 04-06 + Special 02-03 (BD 10-bit 1280x720 x264 AAC)",
            [[4, 6]],
        ),
    ],
)
def test_parser_noise(title: str, episodes: list) -> None:
    assert [list(r) for r in parse_release(title).episodes] == episodes


def test_special_number_is_special_and_movie_never_matches_series() -> None:
    assert parse_release("[Oni-Sigh] Show Special - 02 [720p].mkv").is_special
    assert parse_release("[X] Show OVA 1 [720p].mkv").is_special
    assert not parse_release("[DB] Show (Season 1-2+Specials) [1080p]").is_special
    movie = parse_release("[Exiled-Destiny] Show Take On Me (Movie) [Dual Audio]")
    assert movie.is_movie
    assert not matches(movie, 2, 1)
    assert matches(movie, None, None)


@pytest.mark.parametrize(
    "title",
    [
        "[Misubs] Chuunibyou demo Koi ga Shitai! - OVA [BD 1080p][BBD8285B].mkv",
        "[Karui] Chuunibyou Demo Koi ga Shitai! OVA [720p][Sub Indonesia][9F8C5FED].mkv",
        "Chuunibyou demo Koi ga Shitai 13 VOSTFR [OVA] [720p]",
        "[Doremi].Chuunibyou.Demo.Koi.ga.Shitai!.13.OAV.[7788E1A8].mkv",
        "[YYDM-11FANS][Chuunibyou demo Koi ga Shitai!][13V2][BDRIP][720P][X264_AAC][85F99763].mp4",
        "[VF]_Chuunibyou_demo_Koi_ga_Shitai!_-_OVA",
        "[coldhell] Chuunibyou demo KOI ga shitai NCOPED BDMUX",
        "[ADN][Français/VOSTFR] Love, Chunibyo & Other Delusions! .ass (subtitles) files",
    ],
)
def test_s1_rejects_single_ova_and_junk(title: str) -> None:
    assert not accepted(S1, title)


@pytest.mark.parametrize(
    "title",
    [
        "[Kamigami] Chuunibyou demo Koi ga Shitai! 01-12+OVA [BD 1920x1080 x264 Hi10P FLAC MKV Sub(Chs,Cht,Jap)]",
        "[Final8]Chuunibyou demo Koi ga Shitai! 01-12 + Special 01-07 + OVA (BD 10-bit 1920x1080 x264 FLAC)",
        "Chuunibyou Demo Koi Ga Shitai + ONA + OVA Sub Ita [HD 720p]",
        "[FFF] Chuunibyou demo Koi ga Shitai! - Vol.01 [BD][1080p-FLAC]",
        "[Aozora] Chuunibyou demo Koi ga Shitai! - 01/02",
    ],
)
def test_s1_keeps_packs_that_include_ova(title: str) -> None:
    assert accepted(S1, title)


def test_spinoff_shorts_without_kitsu_entry() -> None:
    """Caso real (kitsu 50040): los cortos "Mini" no tienen entrada en Kitsu y su batch
    salía como ⚡ para el ep 9 de la serie."""
    from app.meta.kitsu import spinoff_markers

    meta = AnimeMeta(
        "50040",
        ("Super no Ura de Yani Suu Futari", "Smoking Behind the Supermarket With You"),
        1,
        12,
        "TV",
    )
    markers = spinoff_markers(meta)
    mini = parse_release("[SubsPlease] Super no Ura de Yani Suu Futari Mini (01-12) (720p) [Batch]")
    main = parse_release("[SubsPlease] Super no Ura de Yani Suu Futari (01-12) (480p) [Batch]")
    group = parse_release("[PHTMini] Smoking Behind the Supermarket With You - S01E09 (1080p)")
    assert is_other_entry(mini, markers)
    assert not is_other_entry(main, markers) and not is_other_entry(group, markers)
    # Si la palabra es del propio título, no filtra.
    own = AnimeMeta("1", ("Mini Yuri",), 1, 12, "TV")
    assert ("mini",) not in spinoff_markers(own)
