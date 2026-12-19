"""Pikol Event Manager: Flask app factory and routes.

Run locally:  flask --app app run --debug
Production:   gunicorn "app:create_app()"
"""
import csv
import io
import secrets
import time
from datetime import timedelta, timezone
from functools import wraps

from flask import (Flask, Response, abort, flash, redirect, render_template, request,
                   session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix

import db
import security as sec

try:  # .env is optional; python-dotenv is in requirements.txt
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover
    pass

MANILA = timezone(timedelta(hours=8))  # Asia/Manila has no daylight saving time
HOLD_CHOICES = (12, 24, 48, 72, 168, 336)  # 168 = 7 days, 336 = 14 days (in-person payment)
PAYMENT_LABELS = {"bank_transfer": "Bank transfer", "in_person": "In person"}

register_limiter = sec.RateLimiter(limit=10, window=600)   # 10 sign-ups per IP per 10 minutes
lookup_limiter = sec.RateLimiter(limit=60, window=600)     # status look-ups per IP
login_limiter = sec.RateLimiter(limit=5, window=900)       # 5 wrong passwords, then a 15 minute lockout


def create_app(test_config=None):
    app = Flask(__name__)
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
        SESSION_COOKIE_SECURE=db.secret("SESSION_COOKIE_SECURE", "0") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if test_config:
        app.config.update(test_config)
    if db.secret("BEHIND_PROXY", "0") == "1":  # set on Render so client IPs are right
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    _register_helpers(app)
    _register_public_routes(app)
    _register_admin_routes(app)
    _register_cli(app)
    return app


def _register_cli(app):
    @app.cli.command("seed-demo")
    def seed_demo():
        """Add a sample event with divisions and a few teams (local testing only)."""
        if db.secret("DATABASE_URL"):
            print("DATABASE_URL is set; refusing to add demo data to a real database.")
            return
        ev = db.add_event("Pikol Holiday Open", "Jan 25, 2027", "Sunrise Courts, Quezon City", 24,
                          "GCash 0917 123 4567 (Pikol Club). Put your reference code in the message.",
                          "Pikol Club", "0917 123 4567 · fb.com/pikolclub", "bank_transfer")
        db.add_event("Thursday Club Night", "Every Thursday, 7 PM", "Barangay Gym", 24,
                     "Pay at the front desk before your first game.", "Coach Mia", "0918 555 1234",
                     "in_person")
        db.add_division(ev, "Mixed Doubles 3.5", "doubles", 16, 800)
        db.add_division(ev, "Men's Doubles Open", "doubles", 12, 1000)
        db.add_division(ev, "Women's Singles", "singles", 8, 500)
        mixed, mens, singles = (d["id"] for d in db.list_divisions(ev))
        teams = [(mixed, "Ana Reyes", "Ben Cruz"), (mixed, "Carla Santos", "Dan Lim"),
                 (mens, "Eli Tan", "Fred Go"), (singles, "Gia Mendoza", None)]
        for i, (div, p1, p2) in enumerate(teams):
            ref, _ = db.register(ev, div, p1, f"team{i}@example.com", f"0917 000 00{i:02d}", p2)
            if i == 1:
                db.set_status(db.get_by_ref(ref)["id"], "confirmed", "Paid via GCash")
        print(f"Demo event {ev} added. Open http://127.0.0.1:5000/e/{ev}")


# ------------------------------------------------------------------ helpers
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
        if request.path.startswith("/admin") or request.path.startswith("/r/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def _globals():
        return {"csrf_token": sec.csrf_token, "is_admin": session.get("admin") is True,
                "payment_labels": PAYMENT_LABELS}

    @app.template_filter("manila")
    def _manila(dt, fmt="%b %d, %Y %I:%M %p"):
        if not dt:
            return ""
        return dt.replace(tzinfo=timezone.utc).astimezone(MANILA).strftime(fmt)

    @app.template_filter("hold_label")
    def _hold_label(hours):
        h = int(hours or db.DEFAULT_HOLD_HOURS)
        return f"{h // 24} days" if h >= 168 and h % 24 == 0 else f"{h} hours"

    @app.template_filter("peso")
    def _peso(n):
        return f"₱{int(n or 0):,}"

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(413)
    @app.errorhandler(429)
    def _error(e):
        msg = {413: "That file is too large (2 MB max)."}.get(e.code, e.description)
        return render_template("error.html", code=e.code, message=msg), e.code


def admin_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if session.get("admin") is not True:
            return redirect(url_for("admin_login", next=request.path))
        return view(*a, **kw)
    return wrapped


def _event_or_404(event_id):
    ev = db.get_event(event_id)
    if not ev:
        abort(404, "Event not found.")
    return ev


def _int(value, default=None, lo=None, hi=None):
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None and n < lo:
        return default
    if hi is not None and n > hi:
        return default
    return n


def _clean(value, limit=200):
    return (value or "").strip()[:limit]


# ------------------------------------------------------------------ public
def _register_public_routes(app):
    @app.get("/")
    def home():
        return render_template("home.html", events=db.list_events(open_only=True))

    @app.get("/e/<int:event_id>")
    def event_page(event_id):
        ev = _event_or_404(event_id)
        return render_template("event.html", ev=ev, divisions=db.list_divisions(event_id))

    @app.route("/e/<int:event_id>/register/<int:div_id>", methods=["GET", "POST"])
    def register(event_id, div_id):
        ev = _event_or_404(event_id)
        dv = db.get_division(div_id)
        if not dv or dv["event_id"] != ev["id"]:
            abort(404, "Division not found.")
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
                ref, err = db.register(
                    ev["id"], dv["id"], _clean(form.get("p1_name")),
                    _clean(form.get("contact_email")), _clean(form.get("contact_phone"), 50),
                    _clean(form.get("p2_name")) if dv["format"] == "doubles" else None)
                if ref:
                    session["new_ref"] = ref
                    return redirect(url_for("registration", ref=ref))
                flash(err, "error")
        left = next((d["left"] for d in db.list_divisions(event_id) if d["id"] == div_id), 0)
        return render_template("register.html", ev=ev, dv=dv, left=left, form=form)

    @app.get("/r/<ref>")
    def registration(ref):
        if lookup_limiter.blocked(sec.client_ip()):
            abort(429, "Too many look-ups. Please wait a few minutes.")
        lookup_limiter.hit(sec.client_ip())
        r = db.get_by_ref(ref)
        if not r:
            abort(404, "We couldn't find that reference code. Check it and try again.")
        just_registered = session.pop("new_ref", None) == r["ref"]
        ev = db.get_event(r["event_id"])
        has_qr = db.get_event_qr(r["event_id"]) is not None
        # Only names and status go to the page; never the email or phone.
        public = {k: r[k] for k in ("ref", "p1_name", "p2_name", "status", "hold_until",
                                    "division", "fee", "event", "event_id")}
        return render_template("registration.html", r=public, ev=ev, has_qr=has_qr,
                               just_registered=just_registered)

    @app.route("/status", methods=["GET", "POST"])
    def status():
        if request.method == "POST":
            ref = _clean(request.form.get("ref"), 20).upper()
            if ref and not ref.startswith("PK-"):
                ref = "PK-" + ref
            if ref:
                return redirect(url_for("registration", ref=ref))
            flash("Enter the reference code you got when you registered.", "error")
        return render_template("status.html")

    @app.get("/qr/<int:event_id>")
    def event_qr(event_id):
        data = db.get_event_qr(event_id)
        mime = sec.image_type(data)
        if not mime:
            abort(404, "No payment QR yet.")
        return Response(data, mimetype=mime, headers={"Cache-Control": "no-cache"})

    @app.get("/privacy")
    def privacy():
        return render_template("privacy.html")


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
                session["admin"] = True
                session.permanent = True
                nxt = request.args.get("next", "")
                if not nxt.startswith("/admin") or nxt.startswith("//"):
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
        vals, err = _event_form(request.form)
        if err:
            flash(err, "error")
            return _admin_home_page(request.form), 400
        event_id = db.add_event(vals["name"], vals["event_date"], vals["venue"], vals["hold_hours"],
                                vals["payment_note"], vals["organizer"], vals["organizer_contact"],
                                vals["payment_mode"])
        flash("Event created. Add its divisions below." +
              (" Upload the payment QR too." if vals["payment_mode"] == "bank_transfer" else ""), "ok")
        return redirect(url_for("admin_event", event_id=event_id))

    @app.get("/admin/e/<int:event_id>")
    @admin_required
    def admin_event(event_id):
        ev = _event_or_404(event_id)
        status_filter = request.args.get("status", "")
        regs = db.list_registrations(event_id)
        counts = {s: sum(r["status"] == s for r in regs) for s in db.STATUSES}
        if status_filter in db.STATUSES:
            regs = [r for r in regs if r["status"] == status_filter]
        return render_template("admin/event.html", ev=ev, divisions=db.list_divisions(event_id),
                               regs=regs, counts=counts, status_filter=status_filter,
                               has_qr=db.get_event_qr(event_id) is not None,
                               hold_choices=HOLD_CHOICES)

    @app.post("/admin/e/<int:event_id>")
    @admin_required
    def admin_update_event(event_id):
        _event_or_404(event_id)
        vals, err = _event_form(request.form)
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
            data = _read_image_upload()
            if data:
                db.save_event_qr(event_id, data)
                flash("Payment QR saved for this event.", "ok")
        return redirect(url_for("admin_event", event_id=event_id))

    @app.post("/admin/e/<int:event_id>/divisions")
    @admin_required
    def admin_add_division(event_id):
        _event_or_404(event_id)
        f = request.form
        name = _clean(f.get("name"))
        fmt = f.get("format") if f.get("format") in ("singles", "doubles") else None
        cap = _int(f.get("cap"), None, 1, 1000)
        fee = _int(f.get("fee"), None, 0, 1_000_000)
        if not name or not fmt or cap is None or fee is None:
            flash("Division needs a name, a format, a cap of 1 or more and a fee (0 is fine).", "error")
        else:
            db.add_division(event_id, name, fmt, cap, fee)
            flash(f"Division {name} added.", "ok")
        return redirect(url_for("admin_event", event_id=event_id) + "#divisions")

    @app.post("/admin/d/<int:div_id>")
    @admin_required
    def admin_update_division(div_id):
        dv = db.get_division(div_id)
        if not dv:
            abort(404, "Division not found.")
        f = request.form
        name = _clean(f.get("name"))
        cap = _int(f.get("cap"), None, 1, 1000)
        fee = _int(f.get("fee"), None, 0, 1_000_000)
        if not name or cap is None or fee is None:
            flash("Division needs a name, a cap of 1 or more and a fee (0 is fine).", "error")
        else:
            db.set_division(div_id, name=name, cap=cap, fee=fee)
            flash(f"Division {name} saved.", "ok")
        return redirect(url_for("admin_event", event_id=dv["event_id"]) + "#divisions")

    @app.post("/admin/reg/<int:reg_id>")
    @admin_required
    def admin_reg_action(reg_id):
        f = request.form
        event_id = _int(f.get("event_id"), 0)
        action = f.get("action")
        note = _clean(f.get("note"), 500) or None
        if action == "extend":
            err = db.extend_hold(reg_id, _int(f.get("hours"), 24, 1, 720))
        elif action in ("confirmed", "rejected", "cancelled", "pending"):
            err = db.set_status(reg_id, action, note)
        else:
            err = "Unknown action."
        flash(err or "Saved.", "error" if err else "ok")
        back = url_for("admin_event", event_id=event_id, status=f.get("status_filter") or None)
        return redirect(back + "#registrations")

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
                r["contact_phone"], r["status"], fmt(r["created_at"]), fmt(r["hold_until"]),
                r["admin_note"])])
        slug = "".join(ch if ch.isalnum() else "-" for ch in ev["name"]).strip("-")[:40] or "event"
        return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{slug}-registrations.csv"'})


def _admin_home_page(new_event_form):
    """The admin event list, with the new-event form filled from `new_event_form`."""
    evs = db.list_events()
    for ev in evs:
        regs = db.list_registrations(ev["id"])
        ev["pending"] = sum(r["status"] == "pending" for r in regs)
        ev["confirmed"] = sum(r["status"] == "confirmed" for r in regs)
    return render_template("admin/home.html", events=evs, hold_choices=HOLD_CHOICES, ev=new_event_form)


def _event_form(f):
    """Validate the event form. Returns (values, None) or (None, error message)."""
    vals = {
        "name": _clean(f.get("name")),
        "event_date": _clean(f.get("event_date"), 50),
        "venue": _clean(f.get("venue")),
        "hold_hours": _int(f.get("hold_hours"), db.DEFAULT_HOLD_HOURS, 1, 720),
        "organizer": _clean(f.get("organizer")),
        "organizer_contact": _clean(f.get("organizer_contact")),
        "payment_mode": f.get("payment_mode", ""),
        "payment_note": _clean(f.get("payment_note"), 500) or None,
    }
    if not vals["name"]:
        return None, "Give the event a name."
    if not vals["organizer"] or not vals["organizer_contact"]:
        return None, "Add the organizer's name and how teams can contact them."
    if vals["payment_mode"] not in db.PAYMENT_MODES:
        return None, "Choose how teams pay: bank transfer or in person."
    if vals["payment_mode"] == "bank_transfer" and not vals["payment_note"]:
        return None, "For bank transfer, add the account name and number teams should pay to."
    return vals, None


def _read_image_upload():
    """The uploaded `qr` file's bytes if it is a real PNG/JPEG/GIF/WebP under 2 MB, else None."""
    f = request.files.get("qr")
    if not f or not f.filename:
        flash("Choose an image file first.", "error")
        return None
    data = f.read(sec.MAX_QR_BYTES + 1)
    if len(data) > sec.MAX_QR_BYTES:
        flash("That image is too large (2 MB max).", "error")
        return None
    if not sec.image_type(data):
        flash("Upload a PNG, JPEG, GIF or WebP image.", "error")
        return None
    return data
