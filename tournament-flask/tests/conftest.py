import os, sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """Fresh, isolated SQLite database for every test."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    import db as dbmod
    dbmod._engine = None
    yield dbmod
    dbmod._engine = None


@pytest.fixture()
def division(db):
    """One event with a doubles division capped at 2."""
    db.add_event("Test Open", "Jan 25, 2027", "Court A", 24)
    ev = db.list_events()[0]
    db.add_division(ev["id"], "Mixed 3.5", "doubles", 2, 500)
    return ev, db.list_divisions(ev["id"])[0]


@pytest.fixture()
def app(db, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_PASSWORD", "letmein")
    import app as appmod
    for lim in (appmod.register_limiter, appmod.lookup_limiter, appmod.login_limiter):
        lim.hits.clear()
    monkeypatch.setattr(appmod.time, "sleep", lambda s: None)
    application = appmod.create_app({"TESTING": True})
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def event(db):
    ev_id = db.add_event("Pikol Open", "Jan 25, 2027", "Court A", 24, "GCash 0917",
                         "Pikol Club", "0917 999 8888", "bank_transfer")
    db.add_division(ev_id, "Mixed 3.5", "doubles", 2, 500)
    db.add_division(ev_id, "Open Singles", "singles", 4, 300)
    divs = db.list_divisions(ev_id)
    return ev_id, divs[0]["id"], divs[1]["id"]
