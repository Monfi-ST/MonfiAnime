"""El nombre tiene que llevar el título: Nyaa casa por el principio de las palabras."""

from __future__ import annotations

import pytest

from app.parsing.release import has_title
from app.sources import nyaa

DAN = nyaa.bases(["Dandadan 2nd Season", "DAN DA DAN Season 2"])
FRI = nyaa.bases(["Sousou no Frieren", "Frieren: Beyond Journey's End"])


@pytest.mark.parametrize(
    "name",
    [
        "[SubsPlease] Dandadan - 19 (1080p) [ABCD1234].mkv",
        "Dan.Da.Dan.S02E07.1080p.NF.WEB-DL.AAC2.0.H.264-VARYG",
        "[Group][DAN DA DAN][07][1080p]",
        "[X] DanDaDan S2 - 07 (Sub. Español)",
    ],
)
def test_same_title(name: str) -> None:
    assert has_title(name, DAN)


@pytest.mark.parametrize(
    "name",
    [
        "[DantalianSubs] Yofukashi no Uta S2 - 07 [1080p HEVC] (Sub. Español)",
        "The Dangers in My Heart - S02E07 - Dance",
    ],
)
def test_other_title(name: str) -> None:
    assert not has_title(name, DAN)


def test_words_accents_and_numbers() -> None:
    assert has_title("[A] Frieren Beyond Journeys End - 05", FRI)
    assert has_title("Sousou.no.Frieren.S01E05", FRI)
    assert has_title("[A] Pokémon Horizons - 05", ["Pokemon Horizons"])
    assert has_title("[A] 86 - Eighty Six - 05", ["86"])
    assert not has_title("[A] Otro - 05 [864x480]", ["86"])
    assert has_title("lo que sea", [""])


def test_real_titles_still_pass() -> None:
    """Todo lo que Nyaa da para Frieren en el RSS guardado lleva su título."""
    from pathlib import Path

    xml = (Path(__file__).parent / "fixtures" / "nyaa_frieren_s2_05.xml").read_text("utf-8")
    items = nyaa.parse_rss(xml)
    assert items and all(has_title(i.title, FRI) for i in items)
