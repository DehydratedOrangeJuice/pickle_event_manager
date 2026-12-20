"""Hardening checks: data integrity, production start-up rules, headers, rate-limit memory."""
import os
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, inspect

import security as sec
from test_app import PNG, login, post, team


# ---- data ----
def _reg(db, ev_id, div_id, n=1):
    ref, err = db.register(ev_id, div_id, f"Ana {n}", f"ana{n}@example.com", f"0917111{n:04d}", f"Ben {n}")
    assert err is None
    return db.get_by_ref(ref)


def _age_hold(db, reg_id, hours=-1):
    from sqlalchemy import update
    with db.engine().begin() as c:
        c.execute(update(db.registrations).where(db.registrations.c.id == reg_id)
                  .values(hold_until=db.now() + timedelta(hours=hours)))


def test_back_to_pending_gets_a_fresh_hold(db, event):
    ev_id, dbl, _ = event
    r = _reg(db, ev_id, dbl)
    _age_hold(db, r["id"])
    assert db.get_by_ref(r["ref"])["status"] == "expired"
    assert db.set_status(r["id"], "pending") is None
    # Without a new deadline the old one would expire it again on the next read.
    again = db.get_by_ref(r["ref"])
    assert again["status"] == "pending"
    assert again["hold_until"] > db.now() + timedelta(hours=23)


def test_confirmed_back_to_pending_gets_a_fresh_hold(db, event):
    ev_id, dbl, _ = event
    r = _reg(db, ev_id, dbl)
    db.set_status(r["id"], "confirmed")
    _age_hold(db, r["id"])
    db.set_status(r["id"], "pending")
    assert db.get_by_ref(r["ref"])["status"] == "pending"


def test_pending_note_keeps_its_deadline(db, event):
    ev_id, dbl, _ = event
    r = _reg(db, ev_id, dbl)
    db.set_status(r["id"], "pending", "called them")
    assert db.get_by_ref(r["ref"])["hold_until"] == r["hold_until"]


def test_list_divisions_counts_per_division(db, event):
    ev_id, dbl, sgl = event
    _reg(db, ev_id, dbl, 1)
    r2 = _reg(db, ev_id, dbl, 2)
    db.set_status(r2["id"], "rejected")
    divs = {d["id"]: d for d in db.list_divisions(ev_id)}
    assert (divs[dbl]["taken"], divs[dbl]["left"]) == (1, 1)
    assert (divs[sgl]["taken"], divs[sgl]["left"]) == (0, 4)


def test_add_division_refuses_unknown_format(db, event):
    with pytest.raises(ValueError):
        db.add_division(event[0], "Triples", "triples", 4, 0)


def test_indexes_added_to_an_existing_database(tmp_path, monkeypatch, db):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    old = create_engine(url)
    db.meta.create_all(old)
    with old.begin() as c:  # an older pikol.db made before the indexes existed
        for name in ("ix_registrations_status_hold", "ix_registrations_event",
                     "ix_registrations_division", "ix_divisions_event"):
            c.exec_driver_sql(f"DROP INDEX {name}")
    monkeypatch.setenv("DATABASE_URL", url)
    db._engine = None
    names = {ix["name"] for ix in inspect(db.engine()).get_indexes("registrations")}
    assert {"ix_registrations_status_hold", "ix_registrations_event", "ix_registrations_division"} <= names


def test_long_valid_email_fits_the_column(db):
    assert db.registrations.c.contact_email.type.length >= 254


# ---- production start-up ----
@pytest.fixture()
def prod_env(monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod.db, "engine", lambda: None)  # never touch a real database
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/x")
    monkeypatch.setenv("SECRET_KEY", "s" * 40)
    monkeypatch.setenv("ADMIN_PASSWORD", "a long pass phrase")
    return appmod


def test_production_needs_a_real_secret_key(prod_env, monkeypatch):
    monkeypatch.delenv("SECRET_KEY")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        prod_env.create_app()


def test_production_needs_a_long_admin_password(prod_env, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(RuntimeError, match="ADMIN_PASSWORD"):
        prod_env.create_app()


def test_production_defaults_to_secure_cookies_and_trusts_render_proxy(prod_env, monkeypatch):
    monkeypatch.delenv("SESSION_COOKIE_SECURE", raising=False)
    monkeypatch.setenv("RENDER", "true")
    app = prod_env.create_app()
    assert app.config["SESSION_COOKIE_SECURE"] is True
    assert type(app.wsgi_app).__name__ == "ProxyFix"


@pytest.mark.skipif(bool(os.environ.get("TEST_DATABASE_URL")), reason="SQLite only")
def test_local_sqlite_runs_without_secrets(db, monkeypatch):
    import app as appmod
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    app = appmod.create_app({"TESTING": True})
    assert app.config["SESSION_COOKIE_SECURE"] is False


# ---- headers and error pages ----
def test_security_headers(client):
    h = client.get("/").headers
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert "form-action 'self'" in h["Content-Security-Policy"]
    assert h["X-Frame-Options"] == "DENY"
    assert "Strict-Transport-Security" not in h  # local http


def test_qr_is_served_sandboxed(client, db, event):
    db.save_event_qr(event[0], PNG)
    r = client.get(f"/qr/{event[0]}")
    assert r.mimetype == "image/png"
    assert "sandbox" in r.headers["Content-Security-Policy"]


def test_wrong_method_gets_the_friendly_page(client):
    r = client.get("/admin/logout")
    assert r.status_code == 405
    assert b"opened that way" in r.data


def test_server_errors_hide_details(app, monkeypatch):
    import app as appmod
    app.config["PROPAGATE_EXCEPTIONS"] = False
    monkeypatch.setattr(appmod.db, "list_events", lambda **kw: 1 / 0)
    r = app.test_client().get("/")
    assert r.status_code == 500
    assert b"ZeroDivision" not in r.data and b"went wrong" in r.data


def test_register_page_shows_slots_left(client, db, event):
    ev_id, dbl, _ = event
    _reg(db, ev_id, dbl)
    assert b"1 slot left" in client.get(f"/e/{ev_id}/register/{dbl}").data


def test_admin_set_pending_via_form(client, db, event):
    ev_id, dbl, _ = event
    r = _reg(db, ev_id, dbl)
    _age_hold(db, r["id"])
    login(client)
    post(client, f"/admin/reg/{r['id']}", {"action": "pending", "event_id": ev_id})
    assert db.get_by_ref(r["ref"])["status"] == "pending"


# ---- security helpers ----
def test_password_check():
    assert sec.password_ok("correct horse", "correct horse")
    assert not sec.password_ok("correct hors", "correct horse")
    assert not sec.password_ok("", "")
    assert not sec.password_ok(None, "x")
    assert not sec.password_ok("\ud800", "x")  # odd input never crashes


def test_rate_limit_check_does_not_store_keys():
    lim = sec.RateLimiter(limit=2, window=60)
    for i in range(100):
        assert not lim.blocked(f"10.0.0.{i}")
    assert len(lim.hits) == 0


def test_rate_limit_memory_stays_bounded(monkeypatch):
    lim = sec.RateLimiter(limit=2, window=60)
    for i in range(10_050):
        lim.hit(f"ip{i}")
    assert len(lim.hits) <= 10_000
    lim.hit("a"); lim.hit("a")
    assert lim.blocked("a")


def test_registering_still_works_end_to_end(client, db, event):
    ev_id, dbl, _ = event
    r = post(client, f"/e/{ev_id}/register/{dbl}", team())
    assert r.status_code == 302


def test_set_division_refuses_cap_below_taken(db, event):
    ev_id, dbl, _ = event
    _reg(db, ev_id, dbl, 1)
    _reg(db, ev_id, dbl, 2)
    assert "can't go below 2" in db.set_division(dbl, cap=1)
    assert db.get_division(dbl)["cap"] == 2
    assert db.set_division(dbl, cap=2, name="Mixed 4.0") is None
    assert db.get_division(dbl)["name"] == "Mixed 4.0"


def test_extend_hold_bounds(db, event):
    ev_id, dbl, _ = event
    r = _reg(db, ev_id, dbl)
    for bad in (0, -5, 721, 10**9, "24", None):
        assert db.extend_hold(r["id"], bad)
    assert db.extend_hold(r["id"], 48) is None


def test_changing_the_admin_password_logs_sessions_out(app, client):
    from test_app import login
    login(client)
    assert client.get("/admin").status_code == 200
    app.config["ADMIN_PASSWORD"] = "a-new-password-123"
    assert client.get("/admin").status_code == 302


def test_old_style_admin_session_is_not_enough(client):
    with client.session_transaction() as s:
        s["admin"] = True
    assert client.get("/admin").status_code == 302


def test_postgres_urls_use_the_installed_driver(db):
    # SQLAlchemy 2.1 reads a bare postgresql:// as psycopg 3, which isn't in requirements.txt.
    for url in ("postgres://u:p@h/d", "postgresql://u:p@h/d?sslmode=require"):
        assert db.pg_url(url).startswith("postgresql+psycopg2://u:p@h/d")
    assert db.pg_url("sqlite:///pikol.db") == "sqlite:///pikol.db"


def test_csp_allows_no_inline_or_outside_scripts(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    assert "script-src 'self';" in csp and "unsafe-inline' " not in csp.split("script-src")[1].split(";")[0]
    assert "default-src 'self'" in csp


def test_pages_use_built_css_not_the_cdn(client):
    html = client.get("/").get_data(as_text=True)
    assert "cdn.tailwindcss.com" not in html
    assert "/static/tailwind.css" in html and "<script>" not in html
    css = client.get("/static/tailwind.css")
    assert css.status_code == 200 and b".bg-court-900" in css.data


def test_health_check_skips_the_database(client, monkeypatch):
    import app as appmod
    monkeypatch.setattr(appmod.db, "engine", lambda: 1 / 0)
    r = client.get("/healthz")
    assert r.status_code == 200 and r.data == b"ok"


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="needs TEST_DATABASE_URL (Postgres)")
def test_workers_starting_together_set_up_the_tables_once(db):
    # Two gunicorn workers on a fresh database both create the tables; the advisory lock
    # makes them take turns instead of failing with duplicate-table errors.
    import threading
    from sqlalchemy import create_engine
    errors = []
    def start():
        try:
            db._setup_schema(create_engine(db.pg_url(os.environ["TEST_DATABASE_URL"])))
        except Exception as e:  # pragma: no cover - only on failure
            errors.append(repr(e))
    workers = [threading.Thread(target=start) for _ in range(6)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert errors == []
