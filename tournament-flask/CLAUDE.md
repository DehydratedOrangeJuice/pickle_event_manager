# Pikol Event Manager (Flask)

Registration and brackets for local pickleball events run by Lloyd.
A team registers for a division; the organizer confirms or rejects each entry by hand.
Payments are handled OUTSIDE the app (bank transfer / over the counter). The app only shows the event's payment QR.

Product notes live in `../eventmanager_md_vault/`; the settled decisions are summarised in `../CLAUDE.md`.
If this file and the vault disagree, ask Lloyd, then update both.

## Stack
- Python 3, Flask (app factory in `app.py`), Jinja templates in `templates/`, static files in `static/`
- Styling: Tailwind v3, built into `static/tailwind.css` and committed (2026-12-20), so Render needs no Node. Config in `tailwind.config.js` (scans `templates/`, `static/app.js`, `*.py`). After adding classes that aren't used anywhere yet, run `npm install` once, then `npm run build:css`, and commit the new `static/tailwind.css`. Mobile-first. Brand details live in `docs/KICKOFF.md`
- Dark mode (2026-12-19): `darkMode: 'class'`. `ink`, `canvas` (page), `surface` (cards/inputs) and the whole `slate` scale are CSS variables in `static/app.css`, so most classes flip on their own; fixed brand/status colours get their dark partner in the same file. Use `bg-surface` for cards, not `bg-paper` (`paper` stays #F8F8F8 for text on navy). The toggle is in the header and remembered in localStorage.
- `static/app.js` (no framework): theme toggle, and in-place updates for pages with `data-swap-root` (admin event page). Links with `data-swap` and every POST form inside it are fetched and only `<main>` is swapped, with a View Transition fade. Without JS everything still works as plain links/forms.
- Bracket layouts (2026-12-20): every bracket page has a **View** switch, "By round" or "Full bracket". By round (default under 768px wide): elimination rounds get round tabs and swipe one round at a time, with the next round peeking in and an edge fade; round robin rounds stack down the page, finished rounds folded; standings show #, Team, W-L, +/- with a tap for the rest. Full bracket (default on wider screens) is the original side-by-side layout. Both use the same match cards (no duplicate markup). `static/theme.js` (loaded in `<head>` without defer, along with the dark-mode pick) sets `html[data-bv]` before paint from `localStorage.bracketView` or the screen width; `static/app.css` does the layout; `static/app.js` (`bracketView`) handles the switch, tabs and hints. Without JavaScript the page shows Full bracket.
- Data layer: `db.py` (SQLAlchemy Core). SQLite locally, Postgres (Neon or Supabase) in production via `DATABASE_URL`
- Hosting (2026-12-20): Render free web service from `../render.yaml` (Blueprint: Singapore, `rootDir: tournament-flask`, gunicorn 2 workers, `PYTHON_VERSION`, health check `/healthz`, which never touches the database so Neon can sleep). Database: Neon free tier, project `weathered-snow-51654768`, Singapore. Secrets (`DATABASE_URL`, `SECRET_KEY`, `ADMIN_PASSWORD`) are `sync: false` and pasted into Render only.
- Demo site (2026-12-20): second Render service `pikol-demo` in `render.yaml` with `DEMO_MODE=1`, on its own free Neon project `pikol-demo` (not a branch: branches share the live project's compute hours). In demo mode `create_app` calls `demo.ensure_fresh()`: an empty database gets `demo.seed()`, and data older than `DEMO_RESET_HOURS` (default 24, 0 = never), or seeded by an older `demo.SEED_VERSION`, is wiped (`db.wipe_all`) and re-seeded. The asset `demo:seeded_at` marks a demo database; a database with events but no marker makes the app refuse to start, so it can never wipe real data. Workers take turns via a Postgres advisory lock (`db.demo_lock`). While awake, each worker re-checks every `DEMO_CHECK_SECONDS` (10 min) on a normal request (never on `/healthz`), so nothing wakes the site on its own. Demo pages get an amber banner, `[Demo]` in the title and `noindex`.
- `db.pg_url` rewrites `postgres://` / `postgresql://` to `postgresql+psycopg2://`: SQLAlchemy 2.1 reads a bare `postgresql://` as psycopg 3, which isn't installed. On Postgres, table setup runs under an advisory lock (`_setup_schema`) so two workers starting on an empty database don't collide.
- Tests: pytest (`tests/`)

## Commands (Windows PowerShell)
```
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then edit values
flask --app app seed-demo     # optional: sample events, organizers, teams, brackets (demo.py) in the local pikol.db
flask --app app seed-demo --fresh   # same, after wiping the local pikol.db (refuses if DATABASE_URL is set)
flask --app app run --debug   # http://127.0.0.1:5000  (admin: /admin, password = ADMIN_PASSWORD)
py -m pytest                  # run after EVERY change to db.py or business rules
py -m pytest tests/test_db.py::test_expired_hold_frees_a_slot   # run one test
$env:TEST_DATABASE_URL="postgresql://..."; py -m pytest   # whole suite on a THROWAWAY Postgres (tables are dropped)
npm install; npm run build:css   # rebuild static/tailwind.css after adding new Tailwind classes
```

## Business rules (do not break)
- A new registration is `pending` and holds a slot until `hold_until` (per-event `hold_hours`, default **24**).
- Statuses: `pending`, `confirmed`, `rejected`, `expired`, `cancelled`.
- Slots taken = `confirmed` + non-expired `pending`. Each division has a `cap`.
- Expired holds flip to `expired` and free their slot. Rejecting also frees a slot.
- Confirming, extending or reviving an `expired`/`rejected`/`cancelled` entry must re-check the cap.
- Divisions are `singles` (one player) or `doubles` (two players). Mostly doubles.
- Each registration has ONE team contact: `contact_email` and `contact_phone` (separate, both required, checked in `db.register` via `validate.py`). Other players give names only. The two players of a doubles team need different names.
- A division's cap can't be set below the number of teams already holding a slot.
- Each event has an `organizer` and at least one organizer contact (`organizer_contact`, one per line, up to 6: phone, email, social page or link; both required in admin) and a `payment_mode`: `bank_transfer` or `in_person`.
- Bank-transfer events need payment details text (account name/number) and can have their own QR. In-person events have no QR; switching to in person deletes it. There is NO site-wide QR (removed 2026-12-19: events can be run by different organizers).
- After registering, show: reference code, fee, hold deadline, how to pay (QR + details, or in person), the organizer contact, and a link to the status page.
- The public status page shows player names and status only. NEVER show email or phone publicly.
- No proof-of-payment uploads and no payment processing.
- One shared admin login (password from env). No per-event admins yet.
- Times are stored as naive UTC and displayed in Asia/Manila.

## Data layer notes
- Agreed db.py changes done 2026-12-19: `contact_email` / `contact_phone`, 24h hold default, per-event QR (`save_event_qr` / `get_event_qr` / `delete_event_qr`, asset `qr:<event_id>`), cap re-check when reviving expired/rejected/cancelled entries (`extend_hold` and `set_status`), env-only `secret()`.
- `register(event_id, division_id, p1_name, contact_email, contact_phone, p2_name=None, by_admin=False, paid=False, note=None)`. Doubles requires `p2_name`. `add_division` returns the new id.
- MVP additions 2026-12-19: `events.payment_note` (text shown next to the QR), `events.organizer`, `events.organizer_contact`, `events.payment_mode` (`PAYMENT_MODES`), `get_event`, `get_division`, `add_event` returns the new id, `set_status` rejects unknown statuses, `register` limits a contact to `MAX_PENDING_PER_CONTACT` (3) pending entries per event (same email or phone).
- Brackets (2026-12-19): `brackets.py` holds the bracket shapes and result logic with no database code; `db.py` stores them in two new tables, `brackets` (one per division, optional) and `matches`. Each match slot is a draw slot (seeded team, or a bye) or is fed by an earlier match's winner/loser (`src1_id`/`src1_kind`). `brackets.resolve()` works out every team from the draw plus the recorded `winner_id`s, so corrections flow through. Functions: `confirmed_teams`, `create_bracket`, `get_bracket`, `delete_bracket`, `record_result`, `clear_result`, `bracket_formats`.
- Bracket rules: only `confirmed` teams go in, drawn by seed number (or random draw); top seeds get the byes. Single elimination needs 2+ teams, double elimination 3+ (max 128), round robins 3 to 16. Double elimination has a reset final, played only if the losers-bracket team wins the grand final. A result can't be changed or cleared while a later match fed by it has a result. The public bracket shows names only.
- Round robin + scores (2026-12-20): formats `round_robin` and `double_round_robin` (3 to 16 teams, `bk.MAX_TEAMS_BY_FORMAT`), side `R`, circle-method schedule (odd counts: one team sits out each round; the second leg swaps team1/team2). `bk.standings()` ranks by `bk.TIEBREAKERS`: wins, head-to-head wins among the tied teams, point difference, points scored, seed. The champion is the top of the table once every match is played. `brackets.seeds` keeps the draw order (for the last tiebreaker). Scores for every format: `matches.score` holds points per game, team1 first (`"11-7, 9-11, 11-5"`, max 3 games, 0 to 99, no level games), parsed by `bk.parse_score`; with a score the games won decide the winner, and a tapped winner that disagrees is refused. Admin match cards have inputs `g<game>_<side>` (`forms.match_score`). Old free-text scores still show but count no points.
- New nullable columns: `engine()` runs `_ensure_columns`, which adds any nullable column missing from an existing table (ALTER TABLE ADD COLUMN; IF NOT EXISTS on Postgres). Use it for future additions instead of telling people to delete `pikol.db`. Non-nullable columns still need a manual step.
- Hardening 2026-12-19 (round 2): the cap check locks the division row (`_lock_division`, `SELECT ... FOR UPDATE` on Postgres) in `register`, `set_status`, `extend_hold`, `set_division` (which now returns an error when the cap would drop below the teams holding a slot) and `create_bracket`; recording a result locks the bracket row. Setting an entry back to `pending` gives it a fresh hold. `contact_email` is `String(254)`. Indexes on `registrations(status, hold_until)`, `registrations.event_id`, `registrations.division_id`, `divisions.event_id`; `engine()` adds missing indexes to an existing database.
- No real migrations: `create_all` won't change existing tables beyond `_ensure_columns` above. A `pikol.db` made before 2026-12-19 lacks `payment_note`, `organizer`, `organizer_contact`, `payment_mode`: delete it, or add the columns with `ALTER TABLE events ADD COLUMN ...` if it has data you want.

## App layout
- `app.py`: app factory, public routes (`/`, `/e/<id>`, `/e/<id>/register/<div>`, `/e/<id>/bracket/<div>`, `/r/<ref>`, `/status`, `/qr/<id>`, `/privacy`, `/healthz`), admin routes under `/admin` (bracket: `/admin/d/<div>/bracket`), `seed-demo` CLI command.
- `validate.py` (2026-12-19): pure input checks shared by `forms.py` and `db.py`. `text()` drops control/invisible characters (a NUL byte breaks Postgres inserts) and extra spaces; `person_name` (1+ letter, max 100, no `< > { } [ ] \ | @ =`), `email`, `phone` (7 to 15 digits; stored without spaces, `+63 9xx` stored as `09xx`; `pretty_phone` / the `phone` filter show it as `0917 123 4567`), `ref_code`, bounded `to_int`. Every `<int:...>` route id is capped at the database maximum, so a huge id is a 404, not a 500. `tests/test_validation.py` throws bad input at every form.
- `forms.py`: form checkers (`event_form`, `division_form`), `to_int`/`clean`, QR upload reading. `dates.py`: `date_block` for the event-card calendar. `brackets.sections()` groups matches for the bracket pages; `db.division_overview()` feeds the admin event page.
- `contacts.py`: splits/joins the organizer contact lines and turns them into buttons (phone → tel:, email → mailto:, Facebook/Instagram/Messenger/TikTok/WhatsApp/Viber/X/YouTube links get the platform's look via `templates/_contacts.html`; only http(s) links become links). The new-event form also takes an optional payment QR.
- `brackets.py`: bracket shapes, seeding, byes, match numbers and round names (pure Python, unit-tested).
- Admin sessions (2026-12-20) carry `sec.admin_stamp(ADMIN_PASSWORD, SECRET_KEY)`, not `True`, so changing the password logs every admin out. Changing the status of a team that is in a bracket flashes a warning (`db.in_bracket`); the bracket keeps it.
- `security.py`: CSRF token, in-memory rate limits (register 10/10 min per IP, login 5 wrong per 15 min), image checks, CSV escaping. Limits are per process.
- Production mode = `DATABASE_URL` set and not SQLite. Then `create_app` refuses to start without a 32+ character `SECRET_KEY` and a 12+ character `ADMIN_PASSWORD`, and cookies are HTTPS-only by default. ProxyFix turns on with `BEHIND_PROXY=1` or when Render's `RENDER` variable is set. Every response gets a CSP (`CSP` in `app.py`: everything `'self'`, no inline scripts; inline styles allowed only for the fill-bar widths), Permissions-Policy, and HSTS when cookies are secure. 405 and 500 errors use `error.html` and never show the error.
- `tests/test_fuzz.py` sends random junk to every route (logged in and out) and fails on any 500. `tests/test_hardening.py` covers the items above.
- Admin event page (`/admin/e/<id>?div=<division id>&status=<status>`): header with a Settings button (event details + QR fold out), at-a-glance tiles, then division tabs (All, one per division, + Division). "All" lists each division on one line; a division tab shows that division's fill, Edit and Bracket. Status tabs and "+ Add team" sit under them. Fold-away panels use `data-panel` (CSS `:target` without JS, `.open` class with JS). Pending entries are highlighted amber on tiles, tabs and cards.
- Organizer-added teams (2026-12-19): `POST /admin/e/<id>/registrations` calls `db.register(..., by_admin=True, paid=..., note=...)`. It skips the open/closed check and the per-contact pending limit, keeps the cap and the doubles partner rule, and can confirm the team straight away.
- `templates/`: Jinja + Tailwind. `_bracket.html` draws a bracket for both the public and admin pages. `_macros.html` holds the status badge, CSRF field and button/input classes (import `with context`).

## League (2026-12-20)
- A separate section for the Pikol League (product rules: `../eventmanager_md_vault/Features/League play.md`). Public: `/league` (redirects to the only public league), `/league/<id>` (podium, leaderboard, this week, last week), `/league/<id>/schedule`, `/league/<id>/teams`, `/league/<id>/join` (team sign-up), `/league/logo/<team id>`. A league team's reference code works on `/r/<ref>` and `/status` like a registration. Admin: `/admin/leagues`, `/admin/league/<id>?tab=teams|scores|standings&week=N`. The header shows a League link only when a public league exists; admin has an Events / Leagues switch.
- `league.py`: pure rules (no database): the 8-team matchday table (`MATCHDAYS`, `WEEK_PLAN`), court rotation, `check_game` (0 to 13, above 11 within 2, no 13-13), `tie_summary` (games, points, capped differential, bonus), `standings` (recursive head-to-head among tied teams, then capped differential, points scored, fewest allowed, recorded deciding games, team number), `needs_decider`, playoff rounds and final places.
- `league_views.py`: the league routes, registered from `create_app`. `db.py` has the tables `leagues`, `league_teams` (status pending/confirmed/rejected/withdrawn, `ref`, `num` given when the schedule is made, contact, two paid flags), `league_players` (name, M/F), `league_ties` (8 score columns `wd_a`..`xb_b`, `decider`), `league_lineups` and `league_deductions`. Logos are assets `logo:<team id>` (same image checks as QR uploads).
- Rules enforced in `db.py`: sign-up needs a full contact and a valid roster (league min/max, min men/women, no duplicate names), one pending team per contact per league, at most `MAX_LEAGUE_SIGNUPS` active sign-ups; at most 8 approved teams; the schedule needs exactly 8 approved teams and freezes them; scores can't change once the playoffs are set; a playoff round 1 result can't change once the round 2 tie it feeds has scores; lineups must match the game (WD two women, MD two men, mixed one of each, one mixed game per player per tie). Players who appear in a lineup can't be removed.
- Input limits (2026-12-20 hardening): rosters 1 to `db.MAX_ROSTER` (20) players, and the sign-up forms show and read exactly `roster_max` rows (`forms.roster_rows`); the week 1 date must be a real YYYY-MM-DD between 2000 and 2100; game times must look like `6:30 PM` or `18:30` (`forms.TIME_RE`). The league tables also carry database CHECK constraints (flags 0/1, roster ranges, statuses, M/F, scores 0 to 13, weeks 1 to 8, deduction points 1 to 10) as a last line of defence; they are created with the tables, so a database made before them (Lloyd's PC preview) doesn't have them. `tests/test_league_validation.py` throws bad input at every league field.
- Demo data (`demo.seed_league`) adds a league three weeks in, with made-up placeholder logos from `static/demo-logos/` (original drawings; don't use real team logos, they are trademarks).

## Security requirements (checklist, implement before launch)
- [x] CSRF protection on all forms
- [x] Spam protection on the public form (honeypot field + limit pending entries per contact phone/email)
- [x] Admin login: constant-time password compare, delay/lockout after failed attempts, Flask session with `SECRET_KEY`
- [x] Longer, non-guessable reference codes (`PK-` + 8 chars, no look-alike letters)
- [x] Replace the Tailwind Play CDN with a built CSS file (2026-12-20)
- [x] Privacy notice wording in `templates/privacy.html` (2026-12-20). The site contact comes from `PRIVACY_CONTACT_NAME` / `PRIVACY_CONTACT_EMAIL`, set in `render.yaml` to Pikol Bacolod, pikolbacolod@proton.me (Lloyd, 2026-12-20); without them the notice points people to the event organizer. Bump `PRIVACY_UPDATED` in `app.py` when the wording changes.
- [x] CSV export must neutralise spreadsheet formulas (prefix cells starting with = + - @ with a quote)
- [x] Privacy notice + consent checkbox (Philippine Data Privacy Act)
- [x] Validate and size-limit QR uploads (images only)
- [x] Secrets only via environment variables, never in code or git
- [x] Validate every form field on the server (types, ranges, lengths, email/phone format, no control characters), not only in the browser

## Conventions
- Keep `db.py` as the only place that touches the database. Routes call its functions.
- Ask before adding a new dependency.
- Make small changes and run `py -m pytest` before saying something is done.
- Never commit `.env` or any `*.db` file. Never touch production data.

## Roadmap
1. ~~`db.py` changes~~ (done 2026-12-19)
2. ~~Public pages (event, register, confirmation, status)~~ (MVP 2026-12-19)
3. ~~Admin (login, confirm/reject/extend, events/divisions/caps, per-event QR upload, CSV)~~ (MVP 2026-12-19)
4. ~~Security checklist above~~ (2026-12-20)
5. ~~Render deployment config~~ (`render.yaml`, 2026-12-20). First deploy pending.
6. ~~Brackets, optional per division: single elimination, double elimination (2026-12-19), round robin, double round robin, per-game scores (2026-12-20)~~
7. Later: email the reference code to the team contact (needs a mail service; ask first)
8. ~~League play~~ (2026-12-20). Stretch: per-event admins

## Reference
`../pikol-registration/` (Streamlit v1, not in this upload) is only a reference for behavior. `db.py` is carried over from it.
