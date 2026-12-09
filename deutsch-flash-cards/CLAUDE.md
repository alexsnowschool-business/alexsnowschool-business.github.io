# Deutsch Flashcards

Status: In Development
Audience: Learners preparing for the German B1 exam and the Leben in Deutschland (LiD) test
Brand tone: Quiet, editorial study room — text-forward, unhurried
Key sections: Nouns and Verbs tabs, filters (group, context, progress, direction), search, flashcard with flip, progress tracking
Notes:
- Single-file app: `index.html` holds all HTML, CSS and JS inline; data lives in `nouns1.js`, `nouns2.js`, `verbs1.js`, `verbs2.js`, `verbs3.js` (global `window.D`). No build step.
- Deployed to Cloudflare (Workers static assets) via `.github/workflows/deploy-deutsch-flash-cards.yml`, configured by `wrangler.toml`; `_headers` sets a strict CSP, so no external requests.
- Progress is stored in `localStorage` (key `deFlash1`); never send it to a server.
- Mobile-first: keep 16px form fields (avoids iOS zoom), 44px+ touch targets, and swipe navigation on the card stage.
- Predates the shared Provenance design system (own palette, emoji in UI); align with `.claude/rules/design-system.md` before any restyle.
