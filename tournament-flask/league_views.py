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


def day(d, weekday=True, year=False):
    """'Fri, Jan 8' (and ', 2027'); strftime's %-d doesn't work on Windows."""
    if not d:
        return ""
    out = f"{d:%a, }" if weekday else ""
    out += f"{d:%b} {d.day}"
    return out + (f", {d.year}" if year else "")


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
    app.add_template_filter(day, "day")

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
                form.get("contact_email"), form.get("contact_phone"),
                forms.league_roster(form, forms.roster_rows(lgr)))
            if err:
                flash(err, "error")
                return render_template("league/join.html", lgr=lgr, form=form, tab="join"), 400
            session["new_ref"] = ref
            return redirect(url_for("registration", ref=ref))
        return render_template("league/join.html", lgr=lgr, form=form, tab="join")

    @app.get("/league/logo/<int:team_id>")
    def league_logo(team_id):
        t = db.get_league_team(team_id)
        data = db.get_team_logo(team_id) if t and (t["status"] == "confirmed" or _is_admin()) else None
        mime = sec.image_type(data)
        if not mime:
            abort(404, "No logo.")
        return Response(data, mimetype=mime, headers={
            "Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'none'; sandbox"})

    # ------------------------------------------------------------------ admin
    def _league_or_404(league_id):
        lgr = db.get_league(league_id)
        if not lgr:
            abort(404, "League not found.")
        return lgr

    def _team_in(league_id, team_id):
        t = db.get_league_team(team_id)
        if not t or t["league_id"] != league_id:
            abort(404, "Team not found.")
        return t

    def _back(league_id, tab=None, anchor="", **kw):
        return redirect(url_for("admin_league", league_id=league_id, tab=tab, **kw) + anchor)

    def _done(err, ok):
        flash(err or ok, "error" if err else "ok")

    @app.get("/admin/leagues")
    @admin_required
    def admin_leagues():
        return render_template("league/admin_list.html", leagues=db.list_leagues(), form={})

    @app.post("/admin/leagues")
    @admin_required
    def admin_create_league():
        vals, err = forms.league_form(request.form)
        if err:
            flash(err, "error")
            return render_template("league/admin_list.html", leagues=db.list_leagues(),
                                   form=request.form), 400
        lid = db.add_league(**vals)
        flash("League created. Open team sign-up under Settings when you're ready.", "ok")
        return redirect(url_for("admin_league", league_id=lid))

    @app.get("/admin/league/<int:league_id>")
    @admin_required
    def admin_league(league_id):
        lgr = _league_or_404(league_id)
        ov = db.league_overview(league_id)
        ov["week"] = current_week(ov)
        all_teams = db.league_teams_of(league_id, statuses=None)
        tab = request.args.get("tab")
        if tab not in ("teams", "scores", "standings"):
            tab = "scores" if ov["weeks"] else "teams"
        week = _int(request.args.get("week"), ov["week"] or 1, 1, lg.PLAYOFF_WEEK)
        return render_template(
            "league/admin.html", lgr=lgr, ov=ov, tab=tab, week=week, all_teams=all_teams,
            by_status={s: [t for t in all_teams if t["status"] == s] for s in db.TEAM_STATUSES},
            lineups=db.tie_lineups(league_id) if tab == "scores" else {},
            roster_rows=forms.roster_rows(lgr))

    @app.post("/admin/league/<int:league_id>")
    @admin_required
    def admin_update_league(league_id):
        _league_or_404(league_id)
        vals, err = forms.league_form(request.form)
        if not err:
            db.set_league(league_id, **vals)
        _done(err, "League saved.")
        return _back(league_id)

    @app.post("/admin/league/<int:league_id>/delete")
    @admin_required
    def admin_delete_league(league_id):
        lgr = _league_or_404(league_id)
        if request.form.get("confirm") != lgr["name"]:
            flash("Type the league's name exactly to delete it.", "error")
            return _back(league_id, anchor="#settings")
        db.delete_league(league_id)
        flash(f"{lgr['name']} deleted.", "ok")
        return redirect(url_for("admin_leagues"))

    @app.post("/admin/league/<int:league_id>/teams")
    @admin_required
    def admin_add_league_team(league_id):
        lgr = _league_or_404(league_id)
        f = request.form
        _, err = db.register_league_team(
            league_id, f.get("team_name"), f.get("contact_name"), f.get("contact_email"),
            f.get("contact_phone"), forms.league_roster(f, forms.roster_rows(lgr)), by_admin=True,
            confirm=bool(f.get("confirm")))
        _done(err, "Team added.")
        return _back(league_id, "teams", "" if err else "#teams-list")

    @app.post("/admin/league/<int:league_id>/t/<int:team_id>")
    @admin_required
    def admin_league_team(league_id, team_id):
        _league_or_404(league_id)
        t = _team_in(league_id, team_id)
        f = request.form
        action = f.get("action")
        if action == "status":
            err = db.set_league_team_status(team_id, f.get("status"))
            ok = f"{t['name']}: {TEAM_STATUS_LABELS.get(f.get('status'), '').lower()}."
        elif action == "edit":
            err = db.set_league_team(team_id, f.get("team_name"), f.get("contact_name"),
                                     f.get("contact_email"), f.get("contact_phone"),
                                     bool(f.get("paid1")), bool(f.get("paid2")), f.get("note"))
            ok = "Team saved."
        elif action == "add_player":
            _, err = db.add_league_player(team_id, f.get("name"), f.get("gender"))
            ok = "Player added."
        elif action == "remove_player":
            err = db.delete_league_player(team_id, _int(f.get("player_id"), 0))
            ok = "Player removed."
        elif action == "logo":
            if f.get("remove"):
                db.delete_team_logo(team_id)
                err, ok = None, "Logo removed."
            else:
                data = forms.read_image_upload("logo")
                if data:
                    db.save_team_logo(team_id, data)
                err, ok = None, "Logo saved." if data else None
                if not data:
                    return _back(league_id, "teams", f"#edit-{team_id}")
        elif action == "delete":
            err = db.delete_league_team(team_id)
            ok = f"{t['name']} deleted."
        else:
            err, ok = "Unknown action.", None
        _done(err, ok)
        if action in ("edit", "add_player", "remove_player", "logo"):
            anchor = f"#edit-{team_id}"     # keep the Edit panel open (CSS :target)
        else:
            anchor = f"#team-{team_id}" if action != "delete" else ""
        return _back(league_id, "teams", anchor)

    @app.post("/admin/league/<int:league_id>/schedule")
    @admin_required
    def admin_league_schedule(league_id):
        _league_or_404(league_id)
        if request.form.get("action") == "delete":
            if not request.form.get("confirm"):
                flash("Tick the box to confirm.", "error")
                return _back(league_id, "teams")
            err = db.delete_league_schedule(league_id)
            _done(err, "Schedule removed.")
            return _back(league_id, "teams")
        err = db.make_league_schedule(league_id, shuffle=bool(request.form.get("shuffle")))
        _done(err, "Schedule made. Enter scores on the Scores tab each game night.")
        return _back(league_id, None if not err else "teams")

    @app.post("/admin/league/<int:league_id>/tie/<int:tie_id>")
    @admin_required
    def admin_league_tie(league_id, tie_id):
        _league_or_404(league_id)
        f = request.form
        games, err = forms.league_tie(f)
        if not err:
            err = db.record_tie(league_id, tie_id, games,
                                decider=_int(f.get("decider"), None) or None,
                                lineups=forms.league_lineup(f) if f.get("has_lineup") else None)
        _done(err, "Scores saved.")
        return _back(league_id, "scores", f"#tie-{tie_id}", week=_int(f.get("week"), None, 1, 8))

    @app.post("/admin/league/<int:league_id>/deductions")
    @admin_required
    def admin_league_deduction(league_id):
        _league_or_404(league_id)
        f = request.form
        if f.get("action") == "delete":
            db.delete_league_deduction(league_id, _int(f.get("deduction_id"), 0))
            err, ok = None, "Deduction removed."
        else:
            err = db.add_league_deduction(league_id, _int(f.get("team_id"), 0),
                                          _int(f.get("week"), 0, 0, 99),
                                          _int(f.get("points"), 0, 0, 99), f.get("note"))
            ok = "Deduction added."
        _done(err, ok)
        return _back(league_id, "standings", "#deductions")

    @app.post("/admin/league/<int:league_id>/deciders")
    @admin_required
    def admin_league_deciders(league_id):
        _league_or_404(league_id)
        order = [i for i in (_int(x, 0) for x in request.form.getlist("winner")[:lg.TEAMS]) if i]
        err = db.set_league_deciders(league_id, order)
        _done(err, "Deciding games saved.")
        return _back(league_id, "standings")

    @app.post("/admin/league/<int:league_id>/playoffs")
    @admin_required
    def admin_league_playoffs(league_id):
        _league_or_404(league_id)
        if request.form.get("action") == "delete":
            err = db.delete_playoffs(league_id)
            _done(err, "Playoffs removed.")
            return _back(league_id, "standings")
        err = db.make_playoffs(league_id)
        _done(err, "Playoffs set from the standings.")
        return _back(league_id, "scores" if not err else "standings", week=lg.PLAYOFF_WEEK if not err else None)
