---
name: Design System
description: Shared visual language — typography, color tokens, iconography, and copy tone
type: always
---

# Design System (Provenance / shared aesthetic)

- **Fonts** (aligned with blog.alexsnowschool.org):
  - Alegreya 400/500 for body, navigation and display figures
  - Alegreya SC 700, lowercase, for headings and the site title
  - Inter 400/500/600 for small UI labels (stat labels, filters, badges, table headers, buttons)
  - Expose them as `--font-body`, `--font-heading`, `--font-ui` in `:root`
- **Colors**: `--ivory`, `--slate`, `--gold` via CSS custom properties; warm palette only — no cool grays, no neons
- **Icons/numbers**: Roman numerals (I. II. III. IV.), no emoji
- **Borders**: 1px hairlines only
- **CTA copy tone**: "Enquire" not "Buy Now" — editorial, unhurried
