"""
Build data/episodes.json directly from the BBC RSS feeds (no local download
needed) and merge in any transcripts already produced under transcripts/, so
the static Read & Listen site has a single data file to fetch.

Run: uv run python scripts/build_episodes_json.py
"""

import hashlib
import json
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.scraper.rss_scraper import RSScraper  # noqa: E402
from src.utils.file_manager import FileManager  # noqa: E402
from src.utils.artist_extractor import ArtistExtractor  # noqa: E402
from src.utils.german_artists import GermanArtists, is_art_related, normalize  # noqa: E402
from src.utils.wikidata_artists import WikidataArtists  # noqa: E402
from src.utils.openrouter_categorizer import OpenRouterCategorizer  # noqa: E402

TRANSCRIPTS_DIR = BASE_DIR / "transcripts"
OUTPUT_FILE = BASE_DIR / "data" / "episodes.json"


# Topics whose episodes are scanned for named artists (besides German-feed,
# Art of Now and curated-artist episodes).
ART_TOPICS = {"Arts", "Art History"}

# Profiles of non-curated artists found in this run, for write_episodes().
ARTIST_PROFILES: dict = {}

_german_artists = None


def german_artists() -> GermanArtists:
    global _german_artists
    if _german_artists is None:
        _german_artists = GermanArtists()
    return _german_artists


# Fallback only: used for topic-gated feeds when the AI label is "Uncategorized"
# (no API key, a failed call, or no clear fit). Deliberately narrow.
ART_LIT_PATTERN = re.compile(
    r"\b(painter|painting|sculpt\w*|artists?|artwork|gallery|architect\w*|poets?|poem|poetry|"
    r"novel|novels|novelist|literature|literary|playwright|shakespeare|renaissance|surrealis\w*|"
    r"expressionis\w*|impressionis\w*)\b",
    re.IGNORECASE,
)


def passes_topic_gate(ep: dict, topic: str) -> bool:
    """Keep a topic-gated-feed episode if an allowlisted artist is in its
    title/description, or the AI labelled it Arts / Art History / Literature.
    An "Uncategorized" label falls back to ART_LIT_PATTERN."""
    text = f"{ep.get('title', '')} {ep.get('description') or ''}"
    if german_artists().in_metadata(text):
        return True
    if topic in RSScraper.GATED_TOPICS:
        return True
    return topic == "Uncategorized" and ART_LIT_PATTERN.search(text) is not None


def _normalize_title(title: str) -> str:
    """Lower-case, accent-free title without a leading "(The) Art of Now:" prefix."""
    title = re.sub(r"^(the )?art of now\s*[:\-–]\s*", "", title.strip(), flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]+", " ", normalize(title)).strip()


_art_of_now_titles = None


def art_of_now_titles() -> set:
    """Normalized titles of every Art of Now episode (BBC's programme page)."""
    global _art_of_now_titles
    if _art_of_now_titles is None:
        data = json.loads((BASE_DIR / "src" / "utils" / "art_of_now_episodes.json").read_text(encoding="utf-8"))
        _art_of_now_titles = {_normalize_title(e["title"]) for e in data["episodes"]}
    return _art_of_now_titles


def keep_episode(feed_name: str, ep: dict) -> bool:
    """Feeds that only partly cover our subject are narrowed: German feeds keep
    art-related episodes only; FEED_TITLE_FILTERS feeds keep pattern matches."""
    text = f"{ep.get('title', '')} {ep.get('description') or ''}"
    pattern = RSScraper.FEED_TITLE_FILTERS.get(feed_name)
    if pattern:
        # Art of Now: the "Seriously..." feed only sometimes says "Art of Now"
        # in the title, so also accept an exact title from BBC's episode list.
        if feed_name == "art_of_now" and _normalize_title(ep.get("title", "")) in art_of_now_titles():
            return True
        return re.search(pattern, text, re.IGNORECASE) is not None
    if feed_name in RSScraper.GERMAN_FEEDS:
        return is_art_related(text) or german_artists().in_metadata(text)
    return True


def slugify(title: str) -> str:
    return hashlib.md5(title.encode("utf-8")).hexdigest()[:10]


def transcript_path(title: str, suffix: str = ".txt") -> Path:
    """Transcript file for an episode title. The transcriber names files after
    the sanitized audio filename, so titles containing ':' or '?' must be
    sanitized the same way to be found again."""
    return TRANSCRIPTS_DIR / f"{FileManager.sanitize_filename(title)}_transcript{suffix}"


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def fetch_episodes_from_rss(scraper: RSScraper = None, categorizer: OpenRouterCategorizer = None) -> list[dict]:
    """Fetch every episode (title/description/published/feed/audio_url) from
    all feeds (BBC + German), deduped by id and narrowed per feed (see keep_episode
    and passes_topic_gate). Callers that already need the raw RSS data
    (e.g. transcribe_daily.py, to find untranscribed episodes) can reuse this
    instead of hitting every feed again via assemble_episodes()."""
    scraper = scraper or RSScraper()
    episodes = []
    seen_ids = set()

    for feed_name, feed_url in scraper.list_available_feeds().items():
        for ep in scraper.get_episodes(feed_url):
            title = ep["title"]
            if not keep_episode(feed_name, ep):
                continue
            episode_id = slugify(title)
            if episode_id in seen_ids:
                continue
            seen_ids.add(episode_id)
            episodes.append(
                {
                    "id": episode_id,
                    "title": title,
                    "description": ep.get("description"),
                    "published": ep.get("published"),
                    "feed": feed_name,
                    "audio_url": ep.get("audio_url"),
                }
            )

    # Topic-gated feeds: categorize now (results are cached by episode id, so
    # assemble_episodes() reuses them for free) and drop off-topic episodes
    # before anything downstream, e.g. the transcription queue, sees them.
    gated = [ep for ep in episodes if ep["feed"] in RSScraper.TOPIC_GATED_FEEDS]
    if gated:
        topics = (categorizer or OpenRouterCategorizer()).categorize(gated)
        dropped = {ep["id"] for ep in gated if not passes_topic_gate(ep, topics[ep["id"]])}
        episodes = [ep for ep in episodes if ep["id"] not in dropped]

    return episodes


def assemble_episodes(raw_episodes: list[dict]) -> list[dict]:
    """Merge transcripts + AI topic categorization onto already-fetched RSS
    episode data (no network RSS calls here — only transcript file reads and
    the OpenRouter categorizer, which itself skips already-cached ids)."""
    episodes = []

    for ep in raw_episodes:
        title = ep["title"]
        transcript_meta = load_json(transcript_path(title, ".json"))
        transcript_txt_path = transcript_path(title)
        has_transcript = transcript_txt_path.exists()

        text = f"{title} {ep.get('description') or ''}"
        transcript_text = transcript_txt_path.read_text(encoding="utf-8") if has_transcript else None
        entry = {
            "id": ep["id"],
            "title": title,
            # Only used by the categorizer; stripped in write_episodes().
            "description": ep.get("description"),
            "published": ep.get("published"),
            "feed": ep.get("feed"),
            # Stream straight from the BBC RSS enclosure — no local
            # download required, and it plays from the deployed site
            # since downloads/*.mp3 is never committed.
            "mp3": ep.get("audio_url"),
            "has_transcript": has_transcript,
            # The transcript text is NOT embedded (it was ~10 MB of the
            # index); the frontend fetches this file on demand.
            "transcript_file": (
                f"transcripts/{transcript_txt_path.name}" if has_transcript else None
            ),
            "word_count": transcript_meta.get("word_count"),
        }
        # Only added when non-default, to keep the frontend index lean.
        lang = RSScraper.FEED_LANGUAGES.get(ep.get("feed"), "en")
        if lang != "en":
            entry["lang"] = lang
        artists = german_artists().find(text, transcript_text)
        if artists:
            entry["artists"] = artists
        # Transient: is this episode *about* art history? An artist in the title,
        # or two or more in the description, is a deliberate signal; a lone
        # passing mention (or transcript mentions) is not enough to relabel it.
        entry["_is_art_history"] = (
            german_artists().in_metadata(title) or len(german_artists().find(text)) >= 2
        )
        episodes.append(entry)

    episodes.sort(key=lambda e: e["title"])

    topics = OpenRouterCategorizer().categorize(episodes)
    for ep in episodes:
        ep["topic"] = topics.get(ep["id"], "Uncategorized")
        if ep.pop("_is_art_history"):
            ep["topic"] = "Art History"

    add_other_artists(episodes)
    return episodes


def add_other_artists(episodes: list[dict], extractor=None, resolver=None) -> None:
    """Artists of any nationality named by the art-related episodes. The AI
    extractor proposes names from title/description; each is kept only if
    Wikidata confirms a notable visual artist (exact name match). Curated German
    artists keep their curated profile. Episodes gain names in `artists`."""
    ga = german_artists()
    curated = {normalize(name): name for name in ga.artists}
    art_episodes = [
        ep for ep in episodes
        if ep["topic"] in ART_TOPICS
        or ep.get("artists")
        or ep["feed"] in RSScraper.GERMAN_FEEDS
        or ep["feed"] == "art_of_now"
    ]
    print(f"Artists: scanning {len(art_episodes)} art-related episode(s)", flush=True)
    proposals = (extractor or ArtistExtractor()).extract(art_episodes)
    resolver = resolver or WikidataArtists()
    to_resolve = [
        proposed for names in proposals.values() for proposed in names
        if normalize(proposed) not in curated
    ]
    profiles = resolver.resolve_many(to_resolve) if to_resolve else {}

    for ep in art_episodes:
        for proposed in proposals.get(ep["id"], []):
            name = curated.get(normalize(proposed))
            if name is None:
                profile = profiles.get(proposed)
                if not profile:
                    continue
                name = curated.get(normalize(profile["name"]), profile["name"])
                if name not in ga.artists:
                    movement = profile["movement"]
                    ARTIST_PROFILES[name] = {
                        "years": profile["years"],
                        "movement": (movement[:1].upper() + movement[1:]) if movement else "Other",
                        "country": profile["country"],
                    }
            if name not in ep.setdefault("artists", []):
                ep["artists"].append(name)


def load_existing_raw_episodes() -> list[dict]:
    """Reload data/episodes.json (if present) in the same shape fetch_episodes_from_rss()
    produces, so episodes that have since rotated out of the BBC RSS feed window (but still
    have a transcript on disk) aren't dropped from the rebuilt output."""
    data = load_json(OUTPUT_FILE)
    episodes = data.get("episodes", []) if isinstance(data, dict) else data
    return [
        {
            "id": ep["id"],
            "title": ep["title"],
            "description": ep.get("description"),
            "published": ep.get("published"),
            "feed": ep.get("feed"),
            "audio_url": ep.get("mp3") or ep.get("source_url"),
        }
        for ep in episodes
    ]


def build() -> list[dict]:
    fresh = fetch_episodes_from_rss()
    seen_ids = {ep["id"] for ep in fresh}
    stale = [ep for ep in load_existing_raw_episodes() if ep["id"] not in seen_ids]
    return assemble_episodes(fresh + stale)


def write_episodes(episodes: list[dict]):
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    # The frontend fetches this file on every visit, so keep it lean: no
    # descriptions (unused by the UI), compact separators, no indentation.
    slim = [{k: v for k, v in ep.items() if k != "description"} for ep in episodes]
    # Profiles only for artists that actually appear, for the frontend's Artists index.
    ga = german_artists()
    used = {name for ep in slim for name in ep.get("artists", [])}
    artists = {name: ga.profile(name) for name in ga.artists if name in used}
    artists.update({name: profile for name, profile in ARTIST_PROFILES.items() if name in used})
    OUTPUT_FILE.write_text(
        json.dumps({"episodes": slim, "artists": artists}, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Wrote {len(episodes)} episodes to {OUTPUT_FILE}")


def main():
    write_episodes(build())


if __name__ == "__main__":
    main()
