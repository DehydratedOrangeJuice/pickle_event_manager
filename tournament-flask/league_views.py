"""League pages: the public league site (/league) and the league admin (/admin/leagues).

Leagues are separate from events (their own teams, schedule and standings), so their
routes live here. db.py does the storage and league.py the rules.
"""
from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request, session, url_for, Response

import db
import forms
import league as lg
import security as sec
import validate
from validate import to_int as _int

# Team colours for the badge when a team has no logo (by team number, then sign-up order).
# Full class names so Tailwind keeps them (tailwind.config.js scans *.py).
TEAM_COLOURS = ("bg-sky-600", "bg-emerald-600", "bg-rose-600", "bg-amber-500",
                "bg-violet-600", "bg-teal-600", "bg-orange-600", "bg-fuchsia-600")
TEAM_STATUS_LABELS = {"pending": "Waiting for approval", "confirmed": "Approved",
                      "rejected": "Not accepted", "withdrawn": "Withdrawn"}


def week_date(lgr, week):
    """The game night of a week (date), or None without a start date."""
    try:
        start = date.fromisoformat(lgr.get("start_date") or "")
    except ValueError:
        return None
    return start + timedelta(days=7 * (week - 1))


def current_week(ov):
    """The week to show first: the first week with a tie still to play, else the last."""
    for week in sorted(ov["weeks"]):
        if any(not t["summary"]["complete"] for rnd in ov["weeks"][week].values() for t in rnd):
            return week
    return max(ov["weeks"]) if ov["weeks"] else None


def initials(name):
    words = [w for w in (name or "").split() if w[:1].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def team_colour(team):
    key = (team.get("num") or 0) - 1 if team.get("num") else team.get("id", 0)
    return TEAM_COLOURS[key % len(TEAM_COLOURS)]


def _public_league_or_404(league_id):
    lgr = db.get_league(league_id)
    if not lgr or not (lgr["is_public"] or _is_admin()):
        abort(404, "League not found.")
    return lgr


def _is_admin():
    from app import _is_admin as check
    return check()


def _overview_or_404(league_id):
    lgr = _public_league_or_404(league_id)
    ov = db.league_overview(league_id)
    ov["week"] = current_week(ov)
    return lgr, ov


def _has_public_league():
    try:
        return db.has_public_league()
    except Exception:  # an error page must still render if the database is down
        return False


def register(app, admin_required, register_limiter):
    @app.context_processor
    def _league_globals():
        return {"has_league": _has_public_league(), "team_colour": team_colour, "initials": initials, "week_date": week_date,
                "lg": lg, "team_status_labels": TEAM_STATUS_LABELS}

    # ------------------------------------------------------------------ public
    @app.get("/league")
    def league_list():
        leagues = db.list_leagues(public_only=True)
        if len(leagues) == 1:
            return redirect(url_for("league_home", league_id=leagues[0]["id"]))
        return render_template("league/list.html", leagues=leagues)

    @app.get("/league/<int:league_id>")
    def league_home(league_id):
        lgr, ov = _overview_or_404(league_id)
        return render_template("league/home.html", lgr=lgr, ov=ov, tab="home")

    @app.get("/league/<int:league_id>/schedule")
    def league_schedule(league_id):
        lgr, ov = _overview_or_404(league_id)
        return render_template("league/schedule.html", lgr=lgr, ov=ov, tab="schedule")

    @app.get("/league/<int:league_id>/teams")
    def league_teams(league_id):
        lgr, ov = _overview_or_404(league_id)
        return render_template("league/teams.html", lgr=lgr, ov=ov, tab="teams")

    @app.route("/league/<int:league_id>/join", methods=["GET", "POST"])
    def league_join(league_id):
        lgr = _public_league_or_404(league_id)
        form = request.form if request.method == "POST" else {}
        if request.method == "POST":
            ip = sec.client_ip()
            if form.get("website"):  # honeypot
                abort(400, "Something went wrong. Please try again.")
            if register_limiter.blocked(ip):
                abort(429, "Too many sign-ups from your connection. Please wait a few minutes.")
            if not form.get("consent"):
                flash("Please agree to the privacy notice so we can keep your team's details.", "error")
                return render_template("league/join.html", lgr=lgr, form=form, tab="join"), 400
            register_limiter.hit(ip)
            ref, err = db.register_league_team(
                league_id, form.get("team_name"), form.get("contact_name"),
                form.get("contact_email"), form.get("contact_phone"), forms.league_roster(form))
            if err:
                flash(err, "error")
                return render_template("league/join.html", lgr=lgr, form=form, tab="join"), 400
            session["new_ref"] = ref
            return redirect(url_for("registration", ref=ref))
        return render_template("league/join.html", lgr=lgr, form=form, tab="join")

    @app.get("/league/logo/<int:team_id>")
    def league_logo(team_id):
        t = db.get_league_team(team_id)
        data = db.get_team_logo(team_id) if t and t["status"] == "confirmed" else None
        mime = sec.image_type(data)
        if not mime:
            abort(404, "No logo.")
        return Response(data, mimetype=mime, headers={
            "Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'none'; sandbox"})
