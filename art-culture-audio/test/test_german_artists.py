"""
Tests for the German-artist matcher and German art keyword filter.
Run with: python3 -m pytest test/test_german_artists.py   (or: python3 test/test_german_artists.py)
All sample text is synthetic.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.utils.german_artists import GermanArtists, is_art_related  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
import build_episodes_json as build  # noqa: E402

ga = GermanArtists()


def test_matches_with_and_without_umlauts():
    assert ga.find("A talk on Albrecht Dürer") == ["Albrecht Dürer"]
    assert ga.find("A talk on Albrecht Durer") == ["Albrecht Dürer"]


def test_alias_resolves_to_canonical_name():
    assert ga.find("Cranach and the Reformation") == ["Lucas Cranach the Elder"]


def test_ambiguous_surnames_do_not_match():
    text = "Kirchner was president; the Richter scale; Sigmund Freud; Bierstadt, Wiesbaden"
    assert ga.find(text) == []


def test_full_names_of_ambiguous_artists_do_match():
    # Results follow the allowlist order (chronological by movement), not text order.
    assert ga.find("Gerhard Richter and Lucian Freud") == ["Lucian Freud", "Gerhard Richter"]


def test_transcript_needs_repeat_mentions():
    assert ga.find("Title", "one passing mention of Klee") == []
    assert ga.find("Title", "Klee. Klee again. And Klee once more.") == ["Paul Klee"]


def test_metadata_needs_only_one_mention():
    assert ga.find("Paul Klee at the Bauhaus") == ["Paul Klee"]


def test_profile_fields():
    profile = ga.profile("Wassily Kandinsky")
    assert profile["link"] == "worked" and profile["movement"] == "Expressionism"


def test_german_art_filter():
    assert is_art_related("Bauhaus – Die berühmteste Schule der Welt")
    assert is_art_related("Die Kunst des Barock")
    assert not is_art_related("Künstliche Intelligenz im Alltag")
    assert not is_art_related("Kunststoff – Wie nachhaltig ist Plastik?")


def _ep(title, description=""):
    return {"title": title, "description": description}


def test_topic_gate_keeps_art_and_literature_labels():
    assert build.passes_topic_gate(_ep("Sam Selvon"), "Literature")
    assert build.passes_topic_gate(_ep("Beauty"), "Art History")
    assert build.passes_topic_gate(_ep("Something"), "Arts")


def test_topic_gate_drops_other_labels_even_with_art_words():
    assert not build.passes_topic_gate(_ep("Populism", "a novel idea"), "Sociology")
    assert not build.passes_topic_gate(_ep("Tony Benn"), "History")


def test_topic_gate_keeps_named_german_artist_regardless_of_label():
    assert build.passes_topic_gate(_ep("Holbein at court"), "History")


def test_topic_gate_uncategorized_falls_back_to_keywords():
    assert build.passes_topic_gate(_ep("John Clare", "the peasant poet"), "Uncategorized")
    assert not build.passes_topic_gate(_ep("Kevin Fong", "space medicine"), "Uncategorized")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
