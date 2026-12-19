"""
Tests for artist extraction parsing, Wikidata name matching and the merge into
episodes. No network: Wikidata entities and the extractor/resolver are fakes.
Run with: python3 test/test_other_artists.py   (or pytest)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from src.utils.artist_extractor import parse_names  # noqa: E402
from src.utils.wikidata_artists import format_years, label_matches, pick_best  # noqa: E402
import build_episodes_json as build  # noqa: E402


def entity(label, occupations, links, aliases=()):
    return {
        "labels": {"en": {"value": label}},
        "aliases": {"en": [{"value": a} for a in aliases]},
        "claims": {"P106": [{"mainsnak": {"datavalue": {"value": {"id": o}}}} for o in occupations]},
        "sitelinks": {f"w{i}": {} for i in range(links)},
    }


PAINTER = "Q1028181"
POLITICIAN = "Q82955"


def test_exact_label_required_not_fuzzy():
    # Wikidata search returned the painter Tony Bennett for "Tony Benn".
    assert pick_best("Tony Benn", {"Q1": entity("Tony Bennett", [PAINTER], 67)}) is None


def test_alias_and_accent_insensitive_match():
    e = entity("Albrecht Dürer", [PAINTER], 120, aliases=["Albrecht Durer"])
    assert label_matches("albrecht durer", e)
    assert pick_best("Albrecht Durer", {"Q2": e}) == "Q2"


def test_non_artist_with_same_name_is_rejected():
    assert pick_best("John Smith", {"Q3": entity("John Smith", [POLITICIAN], 90)}) is None


def test_obscure_namesake_below_sitelink_threshold_is_rejected():
    assert pick_best("Jane Roe", {"Q4": entity("Jane Roe", [PAINTER], 3)}) is None


def test_most_notable_exact_match_wins():
    entities = {"Q5": entity("Paul Smith", [PAINTER], 25), "Q6": entity("Paul Smith", [PAINTER], 80)}
    assert pick_best("Paul Smith", entities) == "Q6"


def test_format_years():
    assert format_years("1881", "1973") == "1881–1973"
    assert format_years("1937", "") == "b. 1937"
    assert format_years("", "") == ""


def test_parse_names_handles_fences_blanks_and_bad_shapes():
    reply = '```json\n{"1": ["Pablo Picasso", " ", "Pablo Picasso", 5], "2": "oops"}\n```'
    assert parse_names(reply, 3) == [["Pablo Picasso"], [], []]
    assert parse_names("not json", 1) is None
    assert parse_names("[1, 2]", 1) is None


class FakeExtractor:
    def __init__(self, proposals):
        self.proposals = proposals
        self.seen = []

    def extract(self, episodes):
        self.seen = [e["id"] for e in episodes]
        return {e["id"]: self.proposals.get(e["id"], []) for e in episodes}


class FakeResolver:
    PROFILES = {"Claude Monet": {"name": "Claude Monet", "years": "1840–1926", "country": "France", "movement": "impressionism"}}

    def resolve(self, name):
        return self.PROFILES.get(name)

    def resolve_many(self, names):
        return {n: self.resolve(n) for n in names}


def ep(id_, topic, feed="the_documentary", artists=None):
    entry = {"id": id_, "title": id_, "topic": topic, "feed": feed}
    if artists:
        entry["artists"] = list(artists)
    return entry


def test_add_other_artists_only_scans_art_related_and_validates():
    build.ARTIST_PROFILES.clear()
    episodes = [ep("a", "Art History"), ep("b", "History"), ep("c", "Arts"), ep("d", "Arts")]
    extractor = FakeExtractor({
        "a": ["Claude Monet", "Tony Benn"],      # Benn is rejected by the resolver
        "b": ["Claude Monet"],                   # never scanned: History topic
        "c": ["Albrecht Dürer", "Claude Monet"],  # curated German artist + validated artist
    })
    build.add_other_artists(episodes, extractor=extractor, resolver=FakeResolver())

    assert extractor.seen == ["a", "c", "d"]
    assert episodes[0]["artists"] == ["Claude Monet"]
    assert "artists" not in episodes[1]
    assert episodes[2]["artists"] == ["Albrecht Dürer", "Claude Monet"]
    assert build.ARTIST_PROFILES["Claude Monet"] == {"years": "1840–1926", "movement": "Impressionism", "country": "France"}
    assert "Albrecht Dürer" not in build.ARTIST_PROFILES  # curated profile is used instead


def test_missing_movement_becomes_other():
    build.ARTIST_PROFILES.clear()

    class R:
        def resolve_many(self, names):
            return {n: {"name": n, "years": "b. 1950", "country": "Brazil", "movement": ""} for n in names}

    build.add_other_artists([ep("x", "Arts")], extractor=FakeExtractor({"x": ["Some Painter"]}), resolver=R())
    assert build.ARTIST_PROFILES["Some Painter"]["movement"] == "Other"


def test_art_of_now_keeps_listed_titles_even_without_the_series_name():
    assert build.keep_episode("art_of_now", {"title": "The Last Exposure", "description": "darkroom photography"})
    assert build.keep_episode("art_of_now", {"title": "Art of Now: Raw Meat", "description": ""})
    assert build.keep_episode("art_of_now", {"title": "Something else", "description": "part of the Art of Now series"})
    assert not build.keep_episode("art_of_now", {"title": "Unrelated Seriously episode", "description": "cooking"})


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
