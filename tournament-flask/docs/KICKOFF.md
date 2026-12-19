# Kickoff

## Design brief (fill this in before the first session)
- Event / league name: Pikol Bacolod Events
- Logo file (put it in `static/`):
- Brand colors (hex): primary #13365E  background #F8F8F8 (set 2026-12-19; Tailwind `court-700`/`court-900` and `paper` in templates/base.html)
- Font preference (or "pick something sporty and readable"):
- Websites whose look I like (2-3 links):
- Tone (e.g. friendly, competitive, clean):
- Most players use: phones (assume mobile-first)
- Payment: set per event (bank transfer with its own QR and account details, or in person); no site-wide QR

## First prompt (paste into Claude Code in Plan mode)
Read CLAUDE.md and db.py first. Make the "Agreed changes not yet in db.py" listed in CLAUDE.md, with tests. Then build the Flask app described there on top of db.py.

Public pages: event page with division cards showing slots left, a registration form (player names plus one team contact with email and phone; two players for doubles, one for singles), a confirmation page with reference code, 24-hour hold deadline, fee and the event's payment QR, and a "check my status" page.

Admin pages behind a password: confirm / reject / extend hold, create events and divisions, set caps, upload a payment QR per event, CSV export.

Use my design brief in docs/KICKOFF.md. Mobile-first, clean sports-brand look with Tailwind.

Propose the file structure and a step-by-step plan first, and wait for my approval. Build slice by slice and run `py -m pytest` after each one.

## Later prompts
- "Work through the security checklist in CLAUDE.md, one item at a time, with tests where possible."
- "Add Render deployment: gunicorn start command, env vars list, and a short deploy README."
- "Create a new branch and design optional per-event brackets as an extension of db.py: single elimination first, then double elimination, then round robin and double round robin. Plan first."
- Stretch goal: "Design league play (teams with a min/max player count, schedule, results, standings). Plan first."

## Optional: Playwright MCP for UI polish
In PowerShell, from this folder (check the current package name in the Claude Code MCP docs first):
    claude mcp add --transport stdio playwright -- npx -y @playwright/mcp@latest
Then ask: "Open the running app, screenshot the register page at phone width and fix layout problems."
