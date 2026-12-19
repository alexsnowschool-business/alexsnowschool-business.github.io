"""
Proposes the visual artists named by art-related episodes, via OpenRouter,
from each episode's title and description. Proposals are only candidates:
build_episodes_json confirms each one against Wikidata (wikidata_artists.py)
before it is shown. Results are cached by episode id; a failed batch is NOT
cached, so it is retried on the next run.
"""

import json
import time
from pathlib import Path
from typing import Dict, List, Optional

import requests

from config import Config
from src.utils.logger import setup_logger
from src.utils.openrouter_categorizer import OPENROUTER_URL
from src.utils.progress import ProgressLogger

logger = setup_logger(__name__)

MAX_NAMES_PER_EPISODE = 12


def parse_names(content: str, count: int) -> Optional[List[List[str]]]:
    """Parse the model's reply into one list of names per programme, or None if
    it is unusable. Tolerates ```json fences; drops non-strings and blanks."""
    content = content.strip()
    if "```json" in content:
        content = content.split("```json")[1].split("```")[0].strip()
    elif "```" in content:
        content = content.split("```")[1].split("```")[0].strip()
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    result = []
    for i in range(count):
        names = parsed.get(str(i + 1), [])
        if not isinstance(names, list):
            names = []
        clean = []
        for n in names:
            if isinstance(n, str) and n.strip() and n.strip() not in clean:
                clean.append(n.strip())
        result.append(clean[:MAX_NAMES_PER_EPISODE])
    return result


class ArtistExtractor:
    def __init__(self, cache_file_path: Optional[Path] = None):
        self.cache_file = cache_file_path or (Config.TOPIC_CACHE_DIR / "openrouter_artists.json")
        self.names: Dict[str, List[str]] = {}
        if self.cache_file.exists():
            try:
                self.names = json.loads(self.cache_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.names = {}
        if not Config.OPENROUTER_API_KEY:
            logger.warning("No OPENROUTER_API_KEY - artist extraction is skipped (only the curated German list applies)")

    def _save(self):
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self.cache_file.write_text(json.dumps(self.names, indent=1, ensure_ascii=False), encoding="utf-8")

    def _call(self, batch: List[Dict], retries: int = 3) -> Optional[List[List[str]]]:
        items = "\n".join(
            f"{i + 1}. Title: {ep['title']}\n   Description: {(ep.get('description') or 'N/A')[:500]}"
            for i, ep in enumerate(batch)
        )
        prompt = f"""For each programme below, list the visual artists (painters, sculptors, printmakers, photographers, architects, designers, cartoonists) that its title or description NAMES. Use each person's full name exactly as written in the text.
Do not include writers, musicians, politicians, presenters, hosts, guests, curators or critics, and do not add anyone who is not named in the text. If none are named, use an empty list.

Programmes:
{items}

Return ONLY a JSON object mapping the programme number to an array of names.
Example: {{"1": ["Pablo Picasso", "Frida Kahlo"], "2": []}}"""
        headers = {"Authorization": f"Bearer {Config.OPENROUTER_API_KEY}", "Content-Type": "application/json"}
        payload = {"model": Config.OPENROUTER_MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": 0}

        for attempt in range(retries):
            try:
                response = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=60)
                response.raise_for_status()
                parsed = parse_names(response.json()["choices"][0]["message"]["content"], len(batch))
                if parsed is not None:
                    return parsed
                raise ValueError("unparseable reply")
            except Exception as e:
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                else:
                    logger.error(f"Artist extraction failed after {retries} attempts: {e}")
        return None

    def extract(self, episodes: List[Dict], batch_size: int = 10) -> Dict[str, List[str]]:
        """Episode id -> proposed artist names, for the given (art-related) episodes."""
        todo = [ep for ep in episodes if ep["id"] not in self.names]
        if todo and Config.OPENROUTER_API_KEY:
            batches = (len(todo) + batch_size - 1) // batch_size
            logger.info(f"Extracting artists for {len(todo)} new art-related episode(s) in {batches} batch(es)")
            progress = ProgressLogger(logger, "Artist extraction", len(todo), every=1, every_seconds=30)
            failed_batches = 0
            for i in range(0, len(todo), batch_size):
                batch = todo[i:i + batch_size]
                result = self._call(batch)
                if result is None:
                    failed_batches += 1  # not cached: retried next run
                else:
                    for ep, names in zip(batch, result):
                        self.names[ep["id"]] = names
                    self._save()
                progress.advance(
                    len(batch),
                    f"batch {i // batch_size + 1}/{batches}, {failed_batches} failed, "
                    f"{sum(1 for e in todo if self.names.get(e['id']))} episodes with names so far",
                )
                if i + batch_size < len(todo):
                    time.sleep(1)
            progress.finish()
        return {ep["id"]: self.names.get(ep["id"], []) for ep in episodes}
