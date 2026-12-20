"""The public demo site (DEMO_MODE=1): sample data on an empty database, a daily reset,
a banner, and never touching a database that holds real events."""
from datetime import timedelta

import pytest


@pytest.fixture()
def demo_app(db, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("ADMIN_PASSWORD", "letmein")
    import app as appmod
    monkeypatch.setattr(appmod, "_check_production_secrets", lambda: None)  # Postgres test runs
    return appmod, appmod.create_app({"TESTING": True})


def _age_marker(db, hours):
    import demo
    db.save_asset(demo.MARKER, (db.now() - timedelta(hours=hours)).isoformat().encode())


def test_empty_database_gets_demo_data_with_every_bracket_format(demo_app, db):
    _, app = demo_app
    events = db.list_events()
    assert len(events) == 5
    formats = {f for e in events for f in db.bracket_formats(e["id"]).values()}
    assert {"single_elim", "double_elim", "round_robin", "double_round_robin"} <= formats
    assert all(e["organizer"] for e in events)


def test_demo_banner_and_noindex(demo_app):
    _, app = demo_app
    r = app.test_client().get("/")
    html = r.get_data(as_text=True)
    assert "Demo site: these are sample events" in html and "starts over every day" in html
    assert r.headers["X-Robots-Tag"] == "noindex, nofollow" and "[Demo]" in html


def test_live_site_has_no_banner_and_no_demo_data(client, db):
    r = client.get("/")               # the regular app fixture: DEMO_MODE unset
    assert "Demo site" not in r.get_data(as_text=True) and "X-Robots-Tag" not in r.headers
    assert db.list_events() == []


def test_restart_keeps_fresh_demo_data(demo_app, db):
    appmod, _ = demo_app
    reg = next(r for e in db.list_events() for r in db.list_registrations(e["id"]))
    db.set_status(reg["id"], "rejected", note="visitor clicked around")
    appmod.create_app({"TESTING": True})          # a second worker, or a restart
    assert len(db.list_events()) == 5
    assert db.get_by_ref(reg["ref"])["status"] == "rejected"


def test_day_old_demo_data_starts_over(demo_app, db):
    appmod, _ = demo_app
    db.add_event("Visitor's test event", "Jan 1, 2027", "Somewhere")
    _age_marker(db, 25)
    appmod.create_app({"TESTING": True})
    names = [e["name"] for e in db.list_events()]
    assert len(names) == 5 and "Visitor's test event" not in names


def test_new_seed_version_starts_over_at_once(demo_app, db):
    """A deploy that changes the sample data (e.g. adds leagues) re-seeds right away,
    not at the next daily reset."""
    import demo
    appmod, _ = demo_app
    db.add_event("Visitor's test event", "Jan 1, 2027", "Somewhere")
    db.save_asset(demo.VERSION_KEY, b"older")      # data from an earlier seed()
    appmod.create_app({"TESTING": True})
    assert "Visitor's test event" not in [e["name"] for e in db.list_events()]
    assert db.get_asset(demo.VERSION_KEY) == demo.SEED_VERSION.encode()
    assert {lg["name"] for lg in db.list_leagues(public_only=True)} >= {"Pikol League Season 1",
                                                                       "Pikol League Season 2"}


def test_demo_without_a_seed_version_starts_over(demo_app, db):
    """Demo databases seeded before versions existed have only the marker."""
    import demo
    appmod, _ = demo_app
    with db.engine().begin() as c:
        c.execute(db.delete(db.assets).where(db.assets.c.name == demo.VERSION_KEY))
    db.add_event("Visitor's test event", "Jan 1, 2027", "Somewhere")
    appmod.create_app({"TESTING": True})
    assert "Visitor's test event" not in [e["name"] for e in db.list_events()]


def test_reset_also_happens_while_the_site_stays_awake(demo_app, db, monkeypatch):
    appmod, app = demo_app
    c = app.test_client()
    db.add_event("Visitor's test event", "Jan 1, 2027", "Somewhere")
    _age_marker(db, 25)
    c.get("/")                                    # check not due yet: nothing happens
    assert len(db.list_events()) == 6
    real = appmod.time.monotonic
    monkeypatch.setattr(appmod.time, "monotonic", lambda: real() + appmod.DEMO_CHECK_SECONDS + 1)
    c.get("/healthz")                             # health checks never trigger it
    assert len(db.list_events()) == 6
    assert c.get("/").status_code == 200
    assert len(db.list_events()) == 5


def test_reset_hours_setting(demo_app, db, monkeypatch):
    import demo
    appmod, _ = demo_app
    _age_marker(db, 25)
    monkeypatch.setenv("DEMO_RESET_HOURS", "0")    # 0 = never reset
    db.add_event("Kept", "Jan 1, 2027", "Somewhere")
    appmod.create_app({"TESTING": True})
    assert len(db.list_events()) == 6
    for bad in ("abc", "-3", "99999"):
        monkeypatch.setenv("DEMO_RESET_HOURS", bad)
        assert demo.reset_hours() == 24


def test_demo_mode_refuses_a_database_with_real_events(db, monkeypatch):
    db.add_event("Real Open", "Jan 25, 2027", "Court A")
    monkeypatch.setenv("DEMO_MODE", "1")
    import app as appmod
    monkeypatch.setattr(appmod, "_check_production_secrets", lambda: None)
    with pytest.raises(RuntimeError, match="not demo data"):
        appmod.create_app({"TESTING": True})
    assert [e["name"] for e in db.list_events()] == ["Real Open"]
