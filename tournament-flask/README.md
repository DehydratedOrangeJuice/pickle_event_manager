# Pikol Event Manager (Flask)

Setup, commands and rules are in `CLAUDE.md`. Start with `docs/KICKOFF.md`.
Product notes are in `../eventmanager_md_vault/`.

Quick start (PowerShell):
    py -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    copy .env.example .env          # set ADMIN_PASSWORD and SECRET_KEY
    py -m pytest
    flask --app app seed-demo       # optional sample event
    flask --app app run --debug     # open http://127.0.0.1:5000

Organizer pages are at http://127.0.0.1:5000/admin (password = ADMIN_PASSWORD in .env).

Production: Render Blueprint in `../render.yaml` (gunicorn, Singapore, health check `/healthz`) with a Neon Postgres database.
