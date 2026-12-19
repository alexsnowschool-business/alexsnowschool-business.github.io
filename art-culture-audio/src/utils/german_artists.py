"""
Deterministic detection of German-born / Germany-based artists in episode text,
driven by the curated allowlist in german_artists.json (no LLM involved, so a
match is reproducible and borderline cases such as Kandinsky or Klee are
decided once, in the data file, rather than per episode).

Also exposes a keyword filter used to keep only art-related episodes from the
large German-language feeds.
"""

import json
import re
import unicodedata
from pathlib import Path
from typing import Dict, List, Optional

DATA_FILE = Path(__file__).parent / "german_artists.json"

# A transcript is long and names are often dropped in passing; require repeat
# mentions there. A single mention in the title/description is enough because
# that text is short and deliberate.
TRANSCRIPT_MIN_MENTIONS = 3

# Whisper may or may not emit umlauts, so everything is compared accent-free.
_ART_KEYWORDS = re.compile(
    r"\b(kunst(?!lich|stoff)|maler|gemalde|bildhauer|skulptur|expressionis|bauhaus|"
    r"renaissance|barock|impressionis|avantgarde)"
)


def normalize(text: str) -> str:
    stripped = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(c for c in stripped if not unicodedata.combining(c))
    return stripped.replace("ß", "ss").lower()


class GermanArtists:
    def __init__(self, data_file: Path = DATA_FILE):
        raw = json.loads(data_file.read_text(encoding="utf-8"))
        self.artists: Dict[str, Dict] = {a["name"]: a for a in raw["artists"]}

        by_alias: Dict[str, str] = {}
        for artist in raw["artists"]:
            for form in [artist["name"], *artist.get("aliases", [])]:
                by_alias[normalize(form)] = artist["name"]
        self._by_alias = by_alias
        # Longest first so "Lucas Cranach the Elder" wins over "Cranach".
        forms = sorted(by_alias, key=len, reverse=True)
        self._pattern = re.compile(r"\b(" + "|".join(re.escape(f) for f in forms) + r")\b")

    def _counts(self, text: str) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for match in self._pattern.finditer(normalize(text)):
            name = self._by_alias[match.group(1)]
            counts[name] = counts.get(name, 0) + 1
        return counts

    def find(self, metadata_text: str, transcript_text: Optional[str] = None) -> List[str]:
        """Artist names found in the title/description (any mention) or in the
        transcript (TRANSCRIPT_MIN_MENTIONS or more). Chronological by allowlist order."""
        found = set(self._counts(metadata_text))
        if transcript_text:
            found |= {n for n, c in self._counts(transcript_text).items() if c >= TRANSCRIPT_MIN_MENTIONS}
        return [name for name in self.artists if name in found]

    def in_metadata(self, metadata_text: str) -> bool:
        return bool(self._counts(metadata_text))

    def profile(self, name: str) -> Dict:
        a = self.artists[name]
        return {"years": a["years"], "movement": a["movement"], "link": a["link"]}


def is_art_related(text: str) -> bool:
    """True if German-language text looks art-related (used to filter feeds)."""
    return bool(_ART_KEYWORDS.search(normalize(text)))
