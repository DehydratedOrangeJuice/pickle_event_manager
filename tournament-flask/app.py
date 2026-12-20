"""Pikol Event Manager: Flask app factory and routes.

Run locally:  flask --app app run --debug
Production:   gunicorn "app:create_app()"
"""
import csv
import hmac
import io
import secrets
import time
from datetime import timedelta, timezone
from functools import wraps

import click
from flask import (Flask, Response, abort, current_app, flash, redirect, render_template, request,
                   session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.routing import IntegerConverter

import brackets as bk
import contacts
import db
import forms
import league_views
import security as sec
import validate
from dates import date_block
from validate import text as _clean, to_int as _int

try:  # .env is optional; python-dotenv is in requirements.txt
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

MANILA = timezone(timedelta(hours=8))  # Asia/Manila has no daylight saving time
HOLD_CHOICES = (12, 24, 48, 72)
PAYMENT_LABELS = {"bank_transfer": "Bank transfer", "in_person": "In person"}

register_limiter = sec.RateLimiter(limit=10, window=600)   # 10 sign-ups per IP per 10 minutes
lookup_limiter = sec.RateLimiter(limit=60, window=600)     # status look-ups per IP
login_limiter = sec.RateLimiter(limit=5, window=900)       # 5 wrong passwords, then a 15 minute lockout


class IdConverter(IntegerConverter):
    """<int:...> in every route, capped at the largest id the database can hold.
    A bigger number is a 404 instead of a database overflow error (a 500)."""

    def __init__(self, map, *args, **kwargs):
        kwargs.setdefault("max", validate.MAX_ID)
        super().__init__(map, *args, **kwargs)


def _safe_admin_path(path):
    """True for a local admin page to go back to after logging in, e.g. /admin/e/3."""
    return (path == "/admin" or path.startswith("/admin/")) and \
        not any(bad in path for bad in ("..", "\\", "//", "\r", "\n"))


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")

PRIVACY_UPDATED = "December 20, 2026"  # change when the privacy notice wording changes

MIN_ADMIN_PASSWORD = 12  # enforced in production only

DEMO_CHECK_SECONDS = 600  # demo site: how often a worker checks whether the daily reset is due


def _demo_mode():
    return db.secret("DEMO_MODE", "0") == "1"


def _is_production():
    """True when the app runs on a real (non-SQLite) database, i.e. on Render."""
    url = db.secret("DATABASE_URL") or ""
    return bool(url) and not url.startswith("sqlite")


def _check_production_secrets():
    """Refuse to start in production with secrets that would make the admin login weak:
    a temporary SECRET_KEY logs everyone out on each restart and breaks forms across
    gunicorn workers, and a short ADMIN_PASSWORD is easy to guess."""
    problems = []
    if len(db.secret("SECRET_KEY") or "") < 32:
        problems.append("SECRET_KEY must be set to a random string of 32+ characters")
    if len(db.secret("ADMIN_PASSWORD") or "") < MIN_ADMIN_PASSWORD:
        problems.append(f"ADMIN_PASSWORD must be at least {MIN_ADMIN_PASSWORD} characters")
    if problems:
        raise RuntimeError("Not starting: " + "; ".join(problems) + ".")


def create_app(test_config=None):
    app = Flask(__name__)
    app.url_map.converters["int"] = IdConverter
    production = _is_production()
    if production:
        _check_production_secrets()
    secret_key = db.secret("SECRET_KEY")
    if not secret_key:
        # Fine for a quick local run; sessions reset on every restart. Set SECRET_KEY in .env.
        secret_key = secrets.token_hex(32)
        app.logger.warning("SECRET_KEY is not set; using a temporary one.")
    app.config.update(
        SECRET_KEY=secret_key,
        ADMIN_PASSWORD=db.secret("ADMIN_PASSWORD"),
        MAX_CONTENT_LENGTH=sec.MAX_QR_BYTES + 64 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # HTTPS-only cookies: on by default in production, off for http://127.0.0.1 locally.
        SESSION_COOKIE_SECURE=db.secret("SESSION_COOKIE_SECURE", "1" if production else "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if test_config:
        app.config.update(test_config)
    # Render sets RENDER=true. Without ProxyFix every visitor would share the proxy's IP,
    # so one person hitting a rate limit would lock everyone out.
    if db.secret("BEHIND_PROXY", "0") == "1" or db.secret("RENDER"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    app.config["DEMO_MODE"] = _demo_mode()
    if app.config["DEMO_MODE"]:
        _start_demo(app)

    _register_helpers(app)
    _register_public_routes(app)
    _register_admin_routes(app)
    league_views.register(app, admin_required, register_limiter)
    _register_cli(app)
    return app


def _start_demo(app):
    """Demo site: sample data on an empty database, started over once it is a day old.
    The reset runs inside the app (on start-up, then checked every DEMO_CHECK_SECONDS while
    visitors are around), so no paid cron job is needed and nothing wakes the site up."""
    import demo
    action = demo.ensure_fresh()
    if action:
        app.logger.warning("Demo data %s.", action)
    next_check = [time.monotonic() + DEMO_CHECK_SECONDS]

    @app.before_request
    def _demo_reset():
        if time.monotonic() < next_check[0] or request.path in ("/healthz",) or \
                request.path.startswith("/static/"):
            return
        next_check[0] = time.monotonic() + DEMO_CHECK_SECONDS
        try:
            done = demo.ensure_fresh()
        except Exception:  # a failed reset must not take the demo down; the old data stays
            app.logger.exception("Demo reset failed.")
            return
        if done:
            app.logger.warning("Demo data %s.", done)


def _register_cli(app):
    @app.cli.command("seed-demo")
    @click.option("--fresh", is_flag=True, help="Delete everything in the local database first.")
    def seed_demo(fresh):
        """Add sample events, organizers, teams and brackets (local testing only)."""
        if db.secret("DATABASE_URL"):
            print("DATABASE_URL is set; refusing to add demo data to a real database.")
            return
        if fresh:
            db.reset_local()
            print("Local database cleared.")
        import demo
        for line in demo.seed():
            print(line)


# ------------------------------------------------------------------ helpers
def _demo_reset_hours(app):
    if not app.config["DEMO_MODE"]:
        return 0
    import demo
    return demo.reset_hours()


def _register_helpers(app):
    @app.before_request
    def _csrf():
        if request.method == "POST":
            sec.check_csrf()

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        # Everything comes from this site: no inline scripts, no CDNs. Inline styles are
        # allowed only for the fill-bar widths (style="width: ..%").
        resp.headers.setdefault("Content-Security-Policy", CSP)
        if app.config["SESSION_COOKIE_SECURE"]:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.path.startswith("/admin") or request.path.startswith("/r/"):
            resp.headers["Cache-Control"] = "no-store"
        if app.config["DEMO_MODE"]:  # keep the fake events out of search results
            resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.context_processor
    def _globals():
        return {"csrf_token": sec.csrf_token, "is_admin": _is_admin(),
                "payment_labels": PAYMENT_LABELS, "bracket_labels": bk.FORMATS,
                "max_games": bk.MAX_GAMES, "tiebreakers": bk.TIEBREAKERS,
                "tab_label": bk.tab_label, "demo_mode": app.config["DEMO_MODE"],
                "demo_reset_hours": _demo_reset_hours(app)}

    @app.template_filter("manila")
    def _manila(dt, fmt="%b %d, %Y %I:%M %p"):
        if not dt:
            return ""
        return dt.replace(tzinfo=timezone.utc).astimezone(MANILA).strftime(fmt)

    @app.template_filter("contacts")
    def _contacts(text):
        return contacts.parse(text)

    @app.template_filter("contact_lines")
    def _contact_lines(text):
        return contacts.split(text)

    @app.template_filter("date_block")
    def _date_block(text):
        return date_block(text)

    @app.template_filter("phone")
    def _phone(p):
        return validate.pretty_phone(p)

    @app.template_filter("peso")
    def _peso(n):
        return f"₱{int(n or 0):,}"

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(405)
    @app.errorhandler(413)
    @app.errorhandler(429)
    def _error(e):
        msg = {413: "That file is too large (2 MB max).",
               405: "That page can't be opened that way."}.get(e.code, e.description)
        return render_template("error.html", code=e.code, message=msg), e.code

    @app.errorhandler(500)
    def _server_error(e):
        # Never show the error itself to visitors; it is in the server log.
        return render_template("error.html", code=500,
                               message="Something went wrong on our side. Please try again."), 500


def _is_admin():
    stamp = sec.admin_stamp(current_app.config["ADMIN_PASSWORD"], current_app.config["SECRET_KEY"])
    got = session.get("admin")
    return bool(stamp) and isinstance(got, str) and hmac.compare_digest(got, stamp)


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not _is_admin():
            return redirect(url_for("admin_login", next=request.path))
        return view(*a, **kw)
    return wrapped


def _event_or_404(event_id):
    ev = db.get_event(event_id)
    if not ev:
        abort(404, "Event not found.")
    return ev


def _event_division_or_404(event_id, div_id):
    ev = _event_or_404(event_id)
    dv = db.get_division(div_id)
    if not dv or dv["event_id"] != ev["id"]:
        abort(404, "Division not found.")
    return ev, dv


def _division_or_404(div_id):
    dv = db.get_division(div_id)
    if not dv:
        abort(404, "Division not found.")
    return _event_or_404(dv["event_id"]), dv


def _register_team(ev, dv, f, **kw):
    """Register a team from a form (public sign-up or organizer add). Returns (ref, error)."""
    # db.register cleans and checks every value (validate.py), so pass them through as sent.
    return db.register(
        ev["id"], dv["id"], f.get("p1_name"), f.get("contact_email"), f.get("contact_phone"),
        f.get("p2_name") if dv["format"] == "doubles" else None, **kw)


# ------------------------------------------------------------------ public
def _register_public_routes(app):
    @app.get("/")
    def home():
        return render_template("home.html", events=db.list_events(open_only=True))

    @app.get("/e/<int:event_id>")
    def event_page(event_id):
        ev = _event_or_404(event_id)
        return render_template("event.html", ev=ev, divisions=db.list_divisions(event_id),
                               bracket_formats=db.bracket_formats(event_id))

    @app.get("/e/<int:event_id>/bracket/<int:div_id>")
    def bracket_page(event_id, div_id):
        ev, dv = _event_division_or_404(event_id, div_id)
        b = db.get_bracket(div_id)
        if not b:
            abort(404, "This division has no bracket yet.")
        return render_template("bracket.html", ev=ev, dv=dv, b=b, sections=bk.sections(b))

    @app.route("/e/<int:event_id>/register/<int:div_id>", methods=["GET", "POST"])
    def register(event_id, div_id):
        ev, dv = _event_division_or_404(event_id, div_id)
        form = request.form if request.method == "POST" else {}
        if request.method == "POST":
            ip = sec.client_ip()
            if form.get("website"):  # honeypot: people never see this field, bots fill it
                abort(400, "Something went wrong. Please try again.")
            if register_limiter.blocked(ip):
                abort(429, "Too many sign-ups from your connection. Please wait a few minutes.")
            if not form.get("consent"):
                flash("Please agree to the privacy notice so we can keep your contact details.", "error")
            else:
                register_limiter.hit(ip)
                ref, err = _register_team(ev, dv, form)
                if ref:
                    session["new_ref"] = ref
                    return redirect(url_for("registration", ref=ref))
                flash(err, "error")
        left = max(dv["cap"] - db.division_taken(div_id), 0)
        return render_template("register.html", ev=ev, dv=dv, left=left, form=form)

    @app.get("/r/<ref>")
    def registration(ref):
        if lookup_limiter.blocked(sec.client_ip()):
            abort(429, "Too many look-ups. Please wait a few minutes.")
        lookup_limiter.hit(sec.client_ip())
        r = db.get_by_ref(ref)
        if not r:
            t = db.get_league_team_by_ref(ref)
            if t and (t["league"]["is_public"] or _is_admin()):
                just_registered = session.pop("new_ref", None) == t["ref"]
                # Names and status only; never the contact's email or phone.
                public = {k: t[k] for k in ("ref", "name", "status", "contact_name", "league_id")}
                return render_template("league/team_status.html", t=public, lgr=t["league"],
                                       players=[{k: p[k] for k in ("name", "gender")} for p in t["players"]],
                                       just_registered=just_registered)
        if not r:
            abort(404, "We couldn't find that reference code. Check it and try again.")
        just_registered = session.pop("new_ref", None) == r["ref"]
        ev = db.get_event(r["event_id"])
        has_qr = db.has_event_qr(r["event_id"])
        # Only names and status go to the page; never the email or phone.
        public = {k: r[k] for k in ("ref", "p1_name", "p2_name", "status", "hold_until",
                                    "division", "fee", "event", "event_id")}
        return render_template("registration.html", r=public, ev=ev, has_qr=has_qr,
                               just_registered=just_registered)

    @app.route("/status", methods=["GET", "POST"])
    def status():
        if request.method == "POST":
            ref = validate.ref_code(request.form.get("ref"))
            if ref:
                return redirect(url_for("registration", ref=ref))
            flash("Enter the reference code you got when you registered, like PK-ABCD2345.", "error")
        return render_template("status.html")

    @app.get("/qr/<int:event_id>")
    def event_qr(event_id):
        data = db.get_event_qr(event_id)
        mime = sec.image_type(data)
        if not mime:
            abort(404, "No payment QR yet.")
        return Response(data, mimetype=mime, headers={
            "Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.get("/healthz")
    def healthz():
        # Render's health check. It doesn't touch the database on purpose: Neon's free tier
        # sleeps when idle, and a check every few seconds would keep it awake all month.
        return "ok", 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"}

    @app.get("/privacy")
    def privacy():
        # Who answers privacy questions: set PRIVACY_CONTACT_NAME / PRIVACY_CONTACT_EMAIL in the
        # environment. Until then the notice points people to each event's organizer.
        email = validate.email(db.secret("PRIVACY_CONTACT_EMAIL", ""))[0]
        return render_template("privacy.html", privacy_updated=PRIVACY_UPDATED, privacy_email=email,
                               privacy_name=validate.text(db.secret("PRIVACY_CONTACT_NAME", ""), 100))


# ------------------------------------------------------------------ admin
def _register_admin_routes(app):
    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if request.method == "POST":
            ip = sec.client_ip()
            if login_limiter.blocked(ip):
                abort(429, "Too many wrong passwords. Try again in 15 minutes.")
            if sec.password_ok(request.form.get("password", ""), app.config["ADMIN_PASSWORD"]):
                login_limiter.reset(ip)
                session.clear()
                session["admin"] = sec.admin_stamp(app.config["ADMIN_PASSWORD"], app.config["SECRET_KEY"])
                session.permanent = True
                nxt = request.args.get("next", "")
                if not _safe_admin_path(nxt):
                    nxt = url_for("admin_home")
                return redirect(nxt)
            login_limiter.hit(ip)
            time.sleep(0.5)  # slow down guessing
            if not app.config["ADMIN_PASSWORD"]:
                flash("ADMIN_PASSWORD is not set on the server. Add it to .env first.", "error")
            else:
                flash("Wrong password.", "error")
        return render_template("admin/login.html")

    @app.post("/admin/logout")
    def admin_logout():
        session.clear()
        return redirect(url_for("home"))

    @app.get("/admin")
    @admin_required
    def admin_home():
        return _admin_home_page({})

    @app.post("/admin/events")
    @admin_required
    def admin_create_event():
        vals, err = forms.event_form(request.form)
        qr = None
        if err:
            flash(err, "error")
        elif vals["payment_mode"] == "bank_transfer" and forms.has_upload():
            qr = forms.read_image_upload()  # flashes its own reason when the image is bad
            err = qr is None
        if err:
            return _admin_home_page(request.form), 400
        event_id = db.add_event(vals["name"], vals["event_date"], vals["venue"], vals["hold_hours"],
                                vals["payment_note"], vals["organizer"], vals["organizer_contact"],
                                vals["payment_mode"])
        if qr:
            db.save_event_qr(event_id, qr)
        flash("Event created. Add its divisions with + Division." +
              (" Add the payment QR under Settings." if vals["payment_mode"] == "bank_transfer" and not qr else ""), "ok")
        return redirect(url_for("admin_event", event_id=event_id))

    @app.get("/admin/e/<int:event_id>")
    @admin_required
    def admin_event(event_id):
        ev = _event_or_404(event_id)
        divisions = db.list_divisions(event_id)
        regs = db.list_registrations(event_id)
        pending, formats, states = db.division_overview(event_id, divisions, regs)
        div_filter = _int(request.args.get("div"), 0)
        if div_filter not in pending:
            div_filter = 0
        if div_filter:
            regs = [r for r in regs if r["division_id"] == div_filter]
        counts = {s: sum(r["status"] == s for r in regs) for s in db.STATUSES}
        total = len(regs)
        status_filter = request.args.get("status", "")
        if status_filter not in db.STATUSES:
            status_filter = ""
        if status_filter:
            regs = [r for r in regs if r["status"] == status_filter]
        return render_template("admin/event.html", ev=ev, divisions=divisions,
                               bracket_formats=formats, states=states,
                               regs=regs, counts=counts, total=total, pending=pending,
                               status_filter=status_filter, div_filter=div_filter,
                               has_qr=db.has_event_qr(event_id),
                               hold_choices=HOLD_CHOICES)

    @app.post("/admin/e/<int:event_id>")
    @admin_required
    def admin_update_event(event_id):
        _event_or_404(event_id)
        vals, err = forms.event_form(request.form)
        if err:
            flash(err, "error")
        else:
            db.set_event(event_id, is_open=1 if request.form.get("is_open") else 0, **vals)
            flash("Event saved.", "ok")
        return redirect(url_for("admin_event", event_id=event_id))

    @app.post("/admin/e/<int:event_id>/qr")
    @admin_required
    def admin_event_qr(event_id):
        ev = _event_or_404(event_id)
        if request.form.get("remove"):
            db.delete_event_qr(event_id)
            flash("Payment QR removed.", "ok")
        elif ev["payment_mode"] != "bank_transfer":
            flash("This event takes payment in person, so it has no QR.", "error")
        else:
            data = forms.read_image_upload()
            if data:
                db.save_event_qr(event_id, data)
                flash("Payment QR saved for this event.", "ok")
        return redirect(url_for("admin_event", event_id=event_id))

    @app.post("/admin/e/<int:event_id>/divisions")
    @admin_required
    def admin_add_division(event_id):
        _event_or_404(event_id)
        vals, err = forms.division_form(request.form, with_format=True)
        if err:
            flash(err, "error")
        else:
            new_id = db.add_division(event_id, vals["name"], vals["format"], vals["cap"], vals["fee"])
            flash(f"Division {vals['name']} added.", "ok")
            return redirect(url_for("admin_event", event_id=event_id, div=new_id) + "#registrations")
        return redirect(url_for("admin_event", event_id=event_id) + "#registrations")

    @app.post("/admin/d/<int:div_id>")
    @admin_required
    def admin_update_division(div_id):
        _, dv = _division_or_404(div_id)
        vals, err = forms.division_form(request.form, with_format=False)
        err = err or db.set_division(div_id, **vals)
        flash(err or f"Division {vals['name']} saved.", "error" if err else "ok")
        return redirect(url_for("admin_event", event_id=dv["event_id"], div=div_id) + "#registrations")

    @app.post("/admin/e/<int:event_id>/registrations")
    @admin_required
    def admin_add_registration(event_id):
        """The organizer adds a team themselves (walk-ins, people who message the organizer)."""
        ev = _event_or_404(event_id)
        f = request.form
        div_id = _int(f.get("division_id"), 0)
        dv = db.get_division(div_id)
        if not dv or dv["event_id"] != event_id:
            flash("Pick a division for this team.", "error")
            return redirect(url_for("admin_event", event_id=event_id) + "#registrations")
        paid = bool(f.get("paid"))
        ref, err = _register_team(ev, dv, f, by_admin=True, paid=paid,
                                  note=_clean(f.get("note"), 500) or None)
        if err:
            flash(err, "error")
        else:
            flash(f"Team added to {dv['name']} as {'confirmed' if paid else 'pending'}. "
                  f"Reference code {ref}.", "ok")
        return redirect(url_for("admin_event", event_id=event_id, div=div_id) + "#registrations")

    @app.post("/admin/reg/<int:reg_id>")
    @admin_required
    def admin_reg_action(reg_id):
        f = request.form
        event_id = _int(f.get("event_id"), 0)
        action = f.get("action")
        note = _clean(f.get("note"), 500) or None
        if action == "extend":
            err = db.extend_hold(reg_id, _int(f.get("hours"), 24, 1, db.MAX_HOLD_HOURS))
        elif action in ("confirmed", "rejected", "cancelled", "pending"):
            err = db.set_status(reg_id, action, note)
            if not err and action != "confirmed" and db.in_bracket(reg_id):
                flash("This team is still in its division's bracket. Results stay as they are; "
                      "delete and redraw the bracket if it shouldn't play.", "error")
        else:
            err = "Unknown action."
        flash(err or "Saved.", "error" if err else "ok")
        back = url_for("admin_event", event_id=event_id, div=_int(f.get("div_filter"), 0) or None,
                       status=f.get("status_filter") or None)
        return redirect(back + "#registrations")

    @app.get("/admin/d/<int:div_id>/bracket")
    @admin_required
    def admin_bracket(div_id):
        ev, dv = _division_or_404(div_id)
        b = db.get_bracket(div_id)
        return render_template("admin/bracket.html", ev=ev, dv=dv, b=b,
                               sections=bk.sections(b) if b else [],
                               teams=[] if b else db.confirmed_teams(div_id))

    @app.post("/admin/d/<int:div_id>/bracket")
    @admin_required
    def admin_create_bracket(div_id):
        _division_or_404(div_id)
        f = request.form
        teams = db.confirmed_teams(div_id)
        # Seed numbers from the form; ties and blanks keep registration order.
        order = sorted(range(len(teams)),
                       key=lambda i: (_int(f.get(f"seed_{teams[i]['id']}"), 10_000, 1, 10_000), i))
        _, err = db.create_bracket(div_id, f.get("format"), [teams[i]["id"] for i in order],
                                   shuffle=bool(f.get("shuffle")))
        flash(err or "Bracket drawn. Record results as matches finish.", "error" if err else "ok")
        return redirect(url_for("admin_bracket", div_id=div_id))

    @app.post("/admin/d/<int:div_id>/bracket/delete")
    @admin_required
    def admin_delete_bracket(div_id):
        _division_or_404(div_id)
        if not request.form.get("confirm"):
            flash("Tick the box to confirm. Deleting the bracket removes all its results.", "error")
        else:
            db.delete_bracket(div_id)
            flash("Bracket deleted. You can draw a new one.", "ok")
        return redirect(url_for("admin_bracket", div_id=div_id))

    @app.post("/admin/d/<int:div_id>/m/<int:match_id>")
    @admin_required
    def admin_match(div_id, match_id):
        _division_or_404(div_id)
        f = request.form
        if f.get("action") == "clear":
            err = db.clear_result(div_id, match_id)
        else:
            winner = None if f.get("action") == "score" else _int(f.get("winner"), 0)
            games, err = forms.match_score(f)
            if not err:
                err = db.record_result(div_id, match_id, winner, games)
        flash(err or "Result saved.", "error" if err else "ok")
        return redirect(url_for("admin_bracket", div_id=div_id) + f"#m{match_id}")

    @app.get("/admin/e/<int:event_id>/export.csv")
    @admin_required
    def admin_export(event_id):
        ev = _event_or_404(event_id)
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["Reference", "Division", "Player 1", "Player 2", "Contact email", "Contact phone",
                    "Status", "Registered (Manila)", "Hold until (Manila)", "Admin note"])
        fmt = app.jinja_env.filters["manila"]
        for r in db.list_registrations(event_id):
            w.writerow([sec.csv_safe(v) for v in (
                r["ref"], r["division"], r["p1_name"], r["p2_name"], r["contact_email"],
                validate.pretty_phone(r["contact_phone"]), r["status"], fmt(r["created_at"]), fmt(r["hold_until"]),
                r["admin_note"])])
        slug = "".join(ch if ch.isalnum() else "-" for ch in ev["name"]).strip("-")[:40] or "event"
        return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{slug}-registrations.csv"'})


def _admin_home_page(new_event_form):
    """The admin event list, with the new-event form filled from `new_event_form`."""
    evs = db.list_events()
    counts = db.status_counts()
    for ev in evs:
        ev["pending"] = counts.get(ev["id"], {}).get("pending", 0)
        ev["confirmed"] = counts.get(ev["id"], {}).get("confirmed", 0)
    return render_template("admin/home.html", events=evs, hold_choices=HOLD_CHOICES, ev=new_event_form)
