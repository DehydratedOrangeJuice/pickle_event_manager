# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working in this folder.

## Where things are

- `tournament-flask/` is the app (Flask + SQLAlchemy Core). **Its `CLAUDE.md` holds the stack, commands, business rules, security checklist and roadmap.** Read it before writing code.
- `eventmanager_md_vault/` is an Obsidian vault with the product notes. `[[wikilinks]]` point to the notes under `Features/`. It describes *what* the app should do; `tournament-flask/CLAUDE.md` describes *how* it is built.
- `pikol-registration/` (Streamlit v1, not in this upload) is an older version, kept only as a behavior reference.

If the vault and `tournament-flask/CLAUDE.md` ever disagree, ask Lloyd, then update both so they match.

## Product in one paragraph

Pikol Event Manager runs local pickleball events. An organizer creates an event and shares the link. A team registers, gets a reference code, and its entry is **pending** for 24 hours. The team pays outside the app, through the event's payment QR or in person. The organizer then **confirms** or **rejects** the entry. Unpaid entries expire after the hold and free their slot. Brackets are optional per event. Fewer than 100 users at peak.

## Product constraints

- **Feature-lite.** One app, one database. No queues, microservices or extra infrastructure.
- **No payment integration and no proof-of-payment uploads.** The app shows a payment QR and records the organizer's decision.
- **Security improvements are always welcome.** Registration is public, so protect it from abuse, and keep admin actions behind a login.

## Decisions settled on 2026-12-19

1. **Team contact:** each registration has one contact person with a separate email and phone number. The other players give names only. The reference code is shown on screen; emailing it is a later feature that needs a mail service.
2. **Payment:** each event names its organizer and organizer contact, and picks a payment mode: **bank transfer** (the event's own QR plus account details) or **in person** (no QR). There is no site-wide QR, because events can be run by different people (changed 2026-12-19).
3. **After registration:** brackets, in this order: single elimination, double elimination, round robin, double round robin (all built by 2026-12-20, with per-game scores). League play (the Pikol League: 8 teams, 8 weeks, public team sign-up with rosters) was built 2026-12-20 as a separate section; see `eventmanager_md_vault/Features/League play.md`.
4. **Hold:** a pending entry holds its slot for **24 hours** by default (per-event setting), then expires.
5. **Admins:** one shared admin login for now. Per-event admins may come later.
6. **Team size:** divisions are singles (1 player) or doubles (2 players). League teams have rosters of 6 to 10 players (at least 3 men and 3 women), set per league.
