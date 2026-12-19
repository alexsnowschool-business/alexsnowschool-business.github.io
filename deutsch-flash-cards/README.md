# Deutsch Flashcards

Static site: index.html + data files in nouns/, verbs/, adjectives/, adverbs/, grammar/ and exam/ (.js). No build step, no server code, no external requests.

## Option A: Cloudflare Pages, drag and drop (easiest)
1. Cloudflare dashboard > Workers & Pages > Create > Pages > Upload assets.
2. Name the project, drag in the unzipped folder (or the zip), click Deploy.
3. You get https://<project>.pages.dev

## Option B: Wrangler CLI
    npm i -g wrangler
    wrangler login
    wrangler pages deploy . --project-name deutsch-flash-cards

## Option C: Git
Push this folder to a repo, connect it in Pages. Framework preset: None. Build command: (empty). Output directory: /

Progress ("I know it") is stored in each visitor's own browser (localStorage), nothing is sent to a server.
If you want only yourself to see it, add Cloudflare Access (Zero Trust) in front of the site.
