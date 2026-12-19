# Deutsch Flashcards

Status: In Development
Audience: Learners preparing for the telc German B1 exam and the Leben in Deutschland (LiD) test
Brand tone: Quiet, editorial study room — text-forward, unhurried
Key sections: Verbs, Nouns, Adjectives, Adverbs, Grammar and telc B1 Exam tabs, filters (group, context, progress, direction), search, flashcard with flip, progress tracking
Notes:
- Single-file app: `index.html` holds all HTML, CSS and JS inline; data lives in `nouns/*.js` (one file per noun group), `verbs/*.js` (one file per verb type), `adjectives/*.js`, `adverbs/*.js` and `grammar/*.js` (B1 grammar topics: rule, pattern table, example) and `exam/*.js` (telc B1 practice: Lesen Teil 1 to 3, Sprachbausteine, Schreiben, Sprechen; prompt on the front, answer and model on the back; original synthetic material, no audio for Hören), each pushing onto global `window.D` (`D.n`, `D.v`, `D.adj`, `D.adv`, `D.g`, `D.e`; the card column layout is documented in each file's header comment). To add a file, create it and add a `<script>` tag in `index.html`; dropdown group order follows script load order. No build step.
- Deployed to Cloudflare (Workers static assets) via `.github/workflows/deploy-deutsch-flash-cards.yml`, configured by `wrangler.toml`; `_headers` sets a strict CSP, so no external requests.
- Progress is stored in `localStorage` (key `deFlash1`); never send it to a server. View state (tab, filters, position) is saved under `deFlash1.view`. Pronunciation: no in-app audio (no robot voice, by choice); each card back links out to dict.cc, which is never embedded (CSP, no external requests).
- Mobile-first: keep 16px form fields (avoids iOS zoom), 44px+ touch targets, and swipe navigation on the card stage.
- Predates the shared Provenance design system (own palette, emoji in UI); align with `.claude/rules/design-system.md` before any restyle.
