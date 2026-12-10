# Deutsch Flashcards

Status: In Development
Audience: Learners preparing for the German B1 exam and the Leben in Deutschland (LiD) test
Brand tone: Quiet, editorial study room — text-forward, unhurried
Key sections: Nouns and Verbs tabs, filters (group, context, progress, direction), search, flashcard with flip, progress tracking
Notes:
- Single-file app: `index.html` holds all HTML, CSS and JS inline; data lives in `nouns/*.js` (one file per noun group) and `verbs/*.js` (one file per verb type), each pushing onto global `window.D`. To add a file, create it and add a `<script>` tag in `index.html`; dropdown group order follows script load order. No build step.
- Deployed to Cloudflare (Workers static assets) via `.github/workflows/deploy-deutsch-flash-cards.yml`, configured by `wrangler.toml`; `_headers` sets a strict CSP, so no external requests.
- Progress is stored in `localStorage` (key `deFlash1`); never send it to a server. View state (tab, filters, position) is saved under `deFlash1.view`. Pronunciation: no in-app audio (no robot voice, by choice); each card back links out to dict.cc, which is never embedded (CSP, no external requests).
- Mobile-first: keep 16px form fields (avoids iOS zoom), 44px+ touch targets, and swipe navigation on the card stage.
- Predates the shared Provenance design system (own palette, emoji in UI); align with `.claude/rules/design-system.md` before any restyle.
