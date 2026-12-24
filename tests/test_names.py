import pytest

from app.names import english, romaji, shown, with_en


@pytest.mark.parametrize(
    ("title", "en"),
    [
        ("Sousou no Frieren", "Frieren: Beyond Journey’s End"),
        ("Sousou no Frieren 3rd Season", "Frieren: Beyond Journey’s End Season 3"),
        ("Boku no Kokoro no Yabai Yatsu 3rd Season", "The Dangers in My Heart Season 3"),
        # Kitsu y AniList no separan igual las palabras.
        ("Kaguya-sama wa Kokurasetai: Tensai-tachi no Renai Zunousen", "Kaguya-sama: Love is War"),
        ("5-toubun no Hanayome", "The Quintessential Quintuplets"),
        # La temporada 2 solo se distingue por el signo.
        ("Bokutachi wa Benkyou ga Dekinai", "We Never Learn: BOKUBEN"),
        ("Bokutachi wa Benkyou ga Dekinai!", "We Never Learn!: BOKUBEN Season 2"),
        # Los que ya se conocen así se quedan como están.
        ("Jujutsu Kaisen", ""),
        ("Nisekoi", ""),
        ("Attack on Titan Season 2", ""),
        ("Un anime que no existe", ""),
        ("", ""),
    ],
)
def test_english(title: str, en: str) -> None:
    assert english(title) == en


def test_the_source_wins_and_the_japanese_goes_below() -> None:
    a = {"title": "Koe no Katachi", "title_en": "The Shape of Voice"}
    assert (shown(a), romaji(a)) == ("The Shape of Voice", "Koe no Katachi")
    b = {"title": "SPY×FAMILY", "title_en": "Spy x Family"}
    assert (shown(b), romaji(b)) == ("SPY×FAMILY", "")
    assert with_en({"title": "Ao no Hako", "poster": "p"})["title_en"] == "Blue Box"
