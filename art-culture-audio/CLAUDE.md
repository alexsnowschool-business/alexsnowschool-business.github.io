# Culture & Audio Archive

Status: In Development
Audience: Researchers, students, and lifelong learners wanting to read along with BBC lectures and cultural broadcasts
Brand tone: Editorial listening room — quiet, unhurried, text-forward

## Key sections
- Library (`index.html#/`) — searchable list of episodes. One filter bar (search, Programme, Topic, and a
  "Filters · N" button opening a panel with Status, Transcript, Language, Artists and Movement); filters that
  are active show as removable chips below the bar, with "Clear all". Programme and search are not chips.
- Episode detail (`index.html#/episode/<id>`) — audio player + full transcript, status tracked in `localStorage`
- History (`index.html#/history`) — episodes with any progress, newest-activity first
- Artists (`index.html#/artists`, `#/artists/<slug>`) — artists named by art-related episodes (any nationality),
  grouped by movement (Roman-numbered, ordered by earliest-born artist), each listing its episodes; a scope switch
  limits it to German artists. The Library's Filters panel has Artists (All / Mentions an artist / German artists)
  plus a Movement dropdown, and episode pages show the artists as chips.

## Data flow
- `scripts/build_episodes_json.py` fetches episode metadata (title, description, published, audio URL)
  directly from every feed in `RSScraper.BBC_FEEDS` — no local download required — merges in any matching
  transcript from `transcripts/*_transcript.txt` / `*_transcript.json` (Whisper output), categorizes each
  episode by description via `src/utils/openrouter_categorizer.py` (OpenRouter API, cached in
  `data/topic_cache/openrouter_categorizations.json`), and writes `data/episodes.json`.
- Requires `OPENROUTER_API_KEY` in `.env` for categorization; without it every episode falls back to
  "Uncategorized".
- Run it to refresh the library: `.venv/bin/python scripts/build_episodes_json.py`
- `data/episodes.json` is the only file the frontend fetches — it is the sole exception carved out of the
  `data/*` gitignore rule (`!data/episodes.json`).
- `scripts/transcribe_daily.py` (run daily by `.github/workflows/daily-transcribe.yml`) scans every RSS feed
  for episodes without a transcript — covering both the old backlog and anything newly published — picks the
  N oldest-published untranscribed ones (`TRANSCRIBE_DAILY_LIMIT` env var, default 5, configurable per-run via
  the workflow's `daily_limit` input), downloads each just long enough to run Whisper, deletes the audio
  again, then reuses that same fetched RSS data with `build_episodes_json.assemble_episodes()` (no second
  RSS fetch) so the new transcripts and AI topic categorization land in `data/episodes.json` together.
  `transcripts/*.txt`/`*.json` are committed (not gitignored) so this backlog persists across daily runs
  instead of re-transcribing the same episodes.

## German art history
- Sources: besides the BBC feeds (now incl. Great Lives, Free Thinking, and Art of Now — which has no feed of its
  own, so it is the `art_of_now` entry pointing at the "Seriously..." feed, narrowed by `FEED_TITLE_FILTERS` or an
  exact title from `src/utils/art_of_now_episodes.json` (BBC's full 74-episode list; only 8 were ever published as
  podcast audio, the rest are BBC Sounds streams with no downloadable file, so they cannot be played or transcribed here);
  Great Lives and Free Thinking are `TOPIC_GATED_FEEDS`: kept only if the AI topic is Arts / Art History /
  Literature, or an allowlisted artist is named, with a keyword fallback when the label is "Uncategorized"),
  `RSScraper.GERMAN_FEEDS` holds Deutschlandfunk Kultur, and BR2 (Kulturwelt, Kulturleben only).
  German feeds are large and mostly off-topic, so `build_episodes_json.keep_episode()` keeps only episodes whose
  title/description pass `is_art_related()` (German art keywords) or name an allowlisted artist.
- Language: `RSScraper.FEED_LANGUAGES` maps feed -> Whisper language; `transcribe_daily.py` passes it through so
  German audio is transcribed as German. `episodes.json` gets `"lang": "de"` on those episodes (omitted for English).
  CI uses `WHISPER_MODEL_SIZE=tiny` for English, but German (`de`) is transcribed with `base` automatically
  (`Config.WHISPER_MODEL_SIZE_BY_LANGUAGE`, env `WHISPER_MODEL_SIZE_DE`); an explicit size passed to
  `WhisperTranscriber(model_size=...)` is never overridden. Each model size is loaded once per process.
- Artists, two sources. (1) Curated German list: `src/utils/german_artists.json` is the allowlist (name, years, movement, `link`: `born` = born in
  present-day Germany, `worked` = born elsewhere with a significant career in Germany, aliases). Matching is
  deterministic (`src/utils/german_artists.py`, accent-insensitive): any mention in title/description, or 3+
  mentions in the transcript. Do not add bare surnames shared with famous non-artists (Kirchner, Richter, Freud,
  Ernst, Dix, Bierstadt-the-Wiesbaden-district…) — use full names.
  (2) Artists of any nationality, from art-related episodes only (topic Arts / Art History, German feeds, Art of
  Now, or a curated-artist hit): `src/utils/artist_extractor.py` asks OpenRouter which visual artists an episode's
  title/description names (cached in `data/topic_cache/openrouter_artists.json`; a failed batch is not cached), then
  `src/utils/wikidata_artists.py` keeps a name only if Wikidata has a notable visual artist (>= 20 sitelinks) whose
  English label/alias matches it EXACTLY — Wikidata's search is fuzzy ("Tony Benn" -> the painter "Tony Bennett"),
  so never loosen this. Years/country/movement come from Wikidata (cached in `wikidata_artists.json`; transient
  failures are retried next run; the request User-Agent is generic on purpose). Without `OPENROUTER_API_KEY` only
  the curated German list applies. Lesser-known artists below the sitelink threshold are intentionally dropped.
- Output: each episode may carry `"artists": [...]`; `episodes.json` also has a top-level `"artists"` map of
  profiles (`years`, `movement`, and `link` born/worked for curated German artists or `country` for the rest). An episode gets topic "Art History" (overriding the AI label) when an artist is in
  its title or two or more are in its description; a lone passing mention does not relabel it.
- `transcribe_daily.py` queues German-feed, Art of Now and artist-titled episodes ahead of the oldest-first backlog.
- Tests: `python3 test/test_german_artists.py`, `python3 test/test_other_artists.py`.

## Listening status (local vs. synced)
- "Unheard"/"In Progress" and the `lastAccessed`/`accessCount` tracking are purely local — stored in each
  browser's `localStorage` (`audioArchiveHistory`), never leave the device, and don't sync anywhere.
- "Completed" can also come from `data/completed.json` (`{ "<episode id>": { title, completed_at } }`),
  which the frontend fetches alongside `episodes.json` and treats as authoritative — `getStatus()` checks it
  before falling back to the local status. This is the cross-device sync path: since this is a single-user
  personal site (no accounts/auth), rather than adding a hosted backend, completing an episode on any device
  syncs to others by manually running the `.github/workflows/mark-completed.yml` workflow_dispatch with the
  episode's exact title (the episode page has a "Copy Title" button for this) — it calls
  `scripts/mark_completed.py`, which hashes the title with the same `slugify()` used for episode ids and
  commits the update. `data/completed.json` is the other exception carved out of the `data/*` gitignore rule.
- The in-page "Mark as Read" button only ever writes to local `localStorage` — it does not trigger the
  workflow — so a device will show "Completed" immediately for itself, but other devices only pick it up
  after the GitHub Action runs and the page is reloaded.

## Backend (unchanged)
- `app.py` / `src/` still hold the Gradio tool used locally to download BBC RSS episodes and run Whisper
  transcription (`src/scraper/rss_scraper.py`, `src/transcription/transcriber.py`). That tool is for content
  production, not for the public site — the static frontend only ever reads `data/episodes.json`.
- `src/utils/history_manager.py` (JSON-file based) is superseded on the frontend by `localStorage` in
  `script.js`; it's unused by the static site but still available for the Gradio tool.

## Notes
- `downloads/*.mp3` are gitignored (large binaries) and never committed. `build_episodes_json.py` instead
  points `mp3` at the BBC RSS enclosure URL (`meta["source_url"]`) when available, so the deployed GitHub
  Pages site streams audio directly from BBC's CDN rather than requiring the local file. Episodes downloaded
  without metadata (no matching `downloads/*.json`) fall back to the local `downloads/` path and are only
  playable locally.
- Roman numerals are used for in-page section ordering (I., II.) per the shared design system — do not
  switch to Arabic numerals or emoji.
