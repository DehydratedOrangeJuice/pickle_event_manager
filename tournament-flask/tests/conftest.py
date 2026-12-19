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
