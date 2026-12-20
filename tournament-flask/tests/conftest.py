import os, sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


# Set TEST_DATABASE_URL to a throwaway Postgres database to run every test against Postgres
# (the database Render uses). Its tables are dropped before each test, so never point it at
# real data. Without it, each test gets a fresh SQLite file.
PG_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """Fresh, isolated database for every test."""
    monkeypatch.setenv("DATABASE_URL", PG_URL or f"sqlite:///{tmp_path / 'test.db'}")
    import db as dbmod
    dbmod._engine = None
    if PG_URL:
        dbmod.meta.drop_all(dbmod.engine())
        dbmod.engine().dispose()
        dbmod._engine = None
    yield dbmod
    if dbmod._engine is not None:
        dbmod._engine.dispose()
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
    if PG_URL:
        # Postgres counts as production: skip the long-secrets check and HTTPS-only cookies,
        # which the test client can't send back.
        monkeypatch.setattr(appmod, "_check_production_secrets", lambda: None)
        monkeypatch.setenv("SESSION_COOKIE_SECURE", "0")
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
