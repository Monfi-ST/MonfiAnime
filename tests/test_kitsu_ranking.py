from app.meta.kitsu import meta_from_attributes
from app.parsing.release import parse_release
from app.ranking import rank
from app.sources.nyaa import NyaaItem


def _attrs(canonical: str, en: str | None, subtype: str = "TV") -> dict:
    return {
        "canonicalTitle": canonical,
        "titles": {"en_jp": canonical, "en": en, "ja_jp": "葬送のフリーレン"},
        "episodeCount": 10,
        "subtype": subtype,
    }


def test_meta_titles_and_season() -> None:
    m = meta_from_attributes(
        "49240", _attrs("Sousou no Frieren 2nd Season", "Frieren: Beyond Journey’s End Season 2")
    )
    assert m.titles == ("Sousou no Frieren 2nd Season", "Frieren: Beyond Journey's End Season 2")
    assert m.season == 2


def test_meta_default_season_1_and_ambiguous() -> None:
    assert meta_from_attributes("1", _attrs("Sousou no Frieren", None)).season == 1
    assert meta_from_attributes("2", _attrs("Mob Psycho 100 III", None)).season == 3
    assert meta_from_attributes("5", _attrs("Spy x Family", None)).season == 1
    assert meta_from_attributes("6", _attrs("86 Part 2", None)).season is None
    assert meta_from_attributes("3", _attrs("Chainsaw Man Movie", None, "movie")).season is None


def test_known_numbers() -> None:
    m = meta_from_attributes("4", _attrs("Kaijuu 8-gou", "Kaiju No. 8"))
    assert m.known_numbers == frozenset({8})


def _item(title: str, seeders: int) -> tuple:
    it = NyaaItem(title, title[:40].ljust(40, "0"), 1, seeders, 0, "1_2", "", False)
    return parse_release(title), it


def test_rank_order() -> None:
    pairs = [
        _item("[A] Show - 05 [1080p]", 500),
        _item("[B] Show - 05 [720p][Sub Español]", 3),
        _item("[C] Show - 05 [2160p][Multi-Subs]", 10),
        _item("[D] Show - 05 [1080p][Multi-Subs]", 50),
        _item("[E] Show (01-12) [1080p][Multi-Subs] [Batch]", 900),
        _item("[F] Show - 05 [480p]", 900),
    ]
    order = [r.group for r, _ in rank(pairs)]
    assert order == ["B", "C", "D", "E", "A", "F"]
