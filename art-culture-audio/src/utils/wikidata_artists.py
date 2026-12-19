"""
Validate and enrich artist names via Wikidata.

The AI extractor only *proposes* names; a name becomes an artist here only if
Wikidata has a visual artist whose English label (or alias) matches it
EXACTLY and who is notable enough (sitelink count). Exact matching matters:
Wikidata's search is fuzzy and resolves e.g. "Tony Benn" to the painter
"Tony Bennett". Results are cached on disk by normalized name; transient
failures are never cached, so they are retried on the next run.
"""

import json
import time
from pathlib import Path
from typing import Dict, List, Optional

import requests

from config import Config
from src.utils.german_artists import normalize
from src.utils.logger import setup_logger
from src.utils.progress import ProgressLogger

logger = setup_logger(__name__)

API = "https://www.wikidata.org/w/api.php"
# Generic client identity on purpose: no personal contact details in requests.
USER_AGENT = "art-culture-audio-archive/1.0 (personal listening archive)"

VISUAL_OCCUPATIONS = {
    "Q1028181", "Q1281618", "Q33231", "Q42973", "Q11569986", "Q483501",
    "Q1925963", "Q15296811", "Q1114448", "Q644687", "Q21550646", "Q2514663",
}
MIN_SITELINKS = 20
REQUEST_PAUSE_SECONDS = 0.3


def _claim_ids(claims: Dict, prop: str) -> List[str]:
    out = []
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and "id" in value:
            out.append(value["id"])
    return out


def _year(claims: Dict, prop: str) -> str:
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and value.get("time", "")[1:5].isdigit():
            return value["time"][1:5].lstrip("0")
    return ""


def label_matches(name: str, entity: Dict) -> bool:
    """True if `name` equals the entity's English label or an English alias
    (accent- and case-insensitive)."""
    wanted = normalize(name).strip()
    forms = [entity.get("labels", {}).get("en", {}).get("value", "")]
    forms += [a.get("value", "") for a in entity.get("aliases", {}).get("en", [])]
    return any(normalize(f).strip() == wanted for f in forms if f)


def pick_best(name: str, entities: Dict[str, Dict]) -> Optional[str]:
    """Qid of the most notable visual artist among `entities` whose label or
    alias exactly matches `name`; None if there is no acceptable match."""
    best, best_links = None, -1
    for qid, entity in entities.items():
        claims = entity.get("claims", {})
        if not set(_claim_ids(claims, "P106")) & VISUAL_OCCUPATIONS:
            continue
        if not label_matches(name, entity):
            continue
        links = len(entity.get("sitelinks", {}))
        if links >= MIN_SITELINKS and links > best_links:
            best, best_links = qid, links
    return best


def format_years(born: str, died: str) -> str:
    if born and died:
        return f"{born}–{died}"
    return f"b. {born}" if born else ""


class WikidataArtists:
    def __init__(self, cache_file: Optional[Path] = None, session: Optional[requests.Session] = None):
        self.cache_file = cache_file or (Config.TOPIC_CACHE_DIR / "wikidata_artists.json")
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})
        self.cache: Dict[str, Optional[Dict]] = {}
        if self.cache_file.exists():
            try:
                self.cache = json.loads(self.cache_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.cache = {}

    def _save(self):
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self.cache_file.write_text(json.dumps(self.cache, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    def _get(self, params: Dict, retries: int = 4) -> Dict:
        """GET with polite pacing and backoff; raises after the last retry."""
        for attempt in range(retries):
            time.sleep(REQUEST_PAUSE_SECONDS)
            try:
                response = self.session.get(API, params={**params, "format": "json"}, timeout=30)
                if response.status_code == 429:
                    time.sleep(float(response.headers.get("Retry-After", 2 ** (attempt + 1))))
                    continue
                response.raise_for_status()
                return response.json()
            except (requests.RequestException, ValueError):
                if attempt == retries - 1:
                    raise
                time.sleep(2 ** (attempt + 1))
        raise RuntimeError("Wikidata request failed")

    def _lookup(self, name: str) -> Optional[Dict]:
        found = self._get({"action": "wbsearchentities", "search": name, "language": "en", "type": "item", "limit": 10})
        ids = [hit["id"] for hit in found.get("search", [])]
        if not ids:
            return None
        entities = self._get({
            "action": "wbgetentities", "ids": "|".join(ids), "props": "claims|sitelinks|labels|aliases", "languages": "en",
        })["entities"]
        qid = pick_best(name, entities)
        if not qid:
            return None

        entity = entities[qid]
        claims = entity.get("claims", {})
        country_ids, movement_ids = _claim_ids(claims, "P27")[:1], _claim_ids(claims, "P135")[:1]
        labels = {}
        if country_ids or movement_ids:
            linked = self._get({"action": "wbgetentities", "ids": "|".join(country_ids + movement_ids), "props": "labels", "languages": "en"})["entities"]
            labels = {k: v.get("labels", {}).get("en", {}).get("value", "") for k, v in linked.items()}
        return {
            "name": entity["labels"]["en"]["value"],
            "qid": qid,
            "years": format_years(_year(claims, "P569"), _year(claims, "P570")),
            "country": labels.get(country_ids[0], "") if country_ids else "",
            "movement": labels.get(movement_ids[0], "") if movement_ids else "",
        }

    def resolve(self, name: str, save: bool = True) -> Optional[Dict]:
        """Profile {name, qid, years, country, movement} or None if `name` is not a
        notable visual artist. Network failures return None without caching."""
        key = normalize(name).strip()
        if key in self.cache:
            return self.cache[key]
        try:
            profile = self._lookup(name)
        except Exception as e:  # transient: retry next run
            logger.warning(f"Wikidata lookup failed for {name!r}: {e}")
            return None
        self.cache[key] = profile
        if save:
            self._save()
        return profile

    def resolve_many(self, names: List[str], save_every: int = 25) -> Dict[str, Optional[Dict]]:
        """Resolve many names with progress logging. Only uncached names hit the
        network; the cache is written every `save_every` lookups and at the end
        (also if interrupted). Returns {name: profile or None}."""
        unique = list(dict.fromkeys(names))
        todo = [n for n in unique if normalize(n).strip() not in self.cache]
        logger.info(f"Wikidata: {len(unique)} distinct name(s), {len(unique) - len(todo)} cached, {len(todo)} to look up")
        progress = ProgressLogger(logger, "Wikidata lookups", len(todo), every=save_every, every_seconds=60)
        accepted = rejected = failed = 0
        try:
            for i, name in enumerate(todo, 1):
                profile = self.resolve(name, save=False)
                if normalize(name).strip() not in self.cache:
                    failed += 1
                elif profile:
                    accepted += 1
                else:
                    rejected += 1
                if i % save_every == 0:
                    self._save()
                progress.advance(1, f"{accepted} artists, {rejected} not artists, {failed} failed")
        finally:
            if todo:
                self._save()
        if todo:
            progress.finish()
        return {n: self.cache.get(normalize(n).strip()) for n in unique}
