"""Sample data for local previews (`flask --app app seed-demo [--fresh]`) and for the public
demo site (DEMO_MODE=1, see ensure_fresh below).

Every name, email and number here is made up (@example.com, 0917 000 xxxx), and the
social links use obviously fake 'example' handles. Never run against a real database.
"""
import os
import random
from datetime import datetime, timedelta

import brackets as bk
import db

FIRST = ["Ana", "Ben", "Carla", "Dan", "Eli", "Fred", "Gia", "Hugo", "Ivy", "Jon", "Kat", "Leo",
         "Mia", "Nico", "Oli", "Paolo", "Quin", "Rica", "Sam", "Tess", "Uly", "Vince", "Wena", "Xian",
         "Yna", "Zed", "Andre", "Bea", "Cris", "Dina", "Enzo", "Faye"]
LAST = ["Reyes", "Cruz", "Santos", "Lim", "Tan", "Go", "Mendoza", "Sy", "Uy", "Ong", "Chua", "Yu",
        "Dy", "Co", "Ko", "Ang", "Villanueva", "Garcia", "Torres", "Ramos", "Aquino", "Lacson"]
# Winner's points first; _play flips them when team 2 wins.
SCORES = [[(11, 7), (11, 8)], [(11, 9), (9, 11), (11, 6)], [(11, 4), (11, 5)], [(12, 10), (11, 9)],
          [(11, 6), (8, 11), (11, 9)], [(11, 3), (11, 7)], [(11, 9)], [(15, 13)]]


class _Names:
    def __init__(self, rnd):
        self.rnd, self.used = rnd, set()

    def __call__(self):
        while True:
            n = f"{self.rnd.choice(FIRST)} {self.rnd.choice(LAST)}"
            if n not in self.used:
                self.used.add(n)
                return n


def _teams(ev, div, fmt, n_confirmed, n_pending, names, counter, note="Paid via GCash"):
    for i in range(n_confirmed + n_pending):
        counter[0] += 1
        k = counter[0]
        p2 = names() if fmt == "doubles" else None
        ref, err = db.register(ev, div, names(), f"team{k}@example.com", f"0917 000 {k:04d}", p2,
                               by_admin=True, paid=i < n_confirmed,
                               note=note if i < n_confirmed else None)
        assert ref, err


def _play(div, rnd, upto=None):
    """Record results for ready matches, `upto` of them (None = until there's a champion)."""
    played = 0
    while upto is None or played < upto:
        b = db.get_bracket(div)
        ready = [m for m in b["matches"] if m["state"] == bk.READY]
        if not ready:
            break
        m = ready[0]
        winner = rnd.choice((1, 1, 2))
        games = [(a, b) if winner == 1 else (b, a) for a, b in rnd.choice(SCORES)]
        assert db.record_result(div, m["id"], winner, games) is None
        played += 1


def seed():
    rnd = random.Random(2027)
    names, counter, out = _Names(rnd), [0], []

    def event(name, date, venue, organizer, contacts, mode, note, open_=True):
        ev = db.add_event(name, date, venue, 24, note, organizer, "\n".join(contacts), mode)
        if not open_:
            db.set_event(ev, is_open=0)
        out.append(f"Event {ev}: {name}")
        return ev

    def division(ev, name, fmt, cap, fee):
        return db.add_division(ev, name, fmt, cap, fee)

    # 1) A big open event: every bracket state at once.
    ev = event("Bacolod Holiday Open", "Jan 24, 2027", "Paglaum Sports Complex, Bacolod",
               "Pikol Bacolod Club",
               ["0917 000 1001", "facebook.com/example.pikolclub", "instagram.com/example.pikolclub",
                "pikolclub@example.com"],
               "bank_transfer", "GCash 0917 000 1001 (Pikol Club). Put your reference code in the message.")
    d = division(ev, "Mixed Doubles 3.5", "doubles", 16, 800)            # open: paid + pending
    _teams(ev, d, "doubles", 5, 3, names, counter)
    d = division(ev, "Men's Doubles Open", "doubles", 8, 1000)           # ongoing double elim
    _teams(ev, d, "doubles", 8, 0, names, counter)
    db.create_bracket(d, "double_elim"); _play(d, rnd, upto=7)
    d = division(ev, "Women's Singles", "singles", 8, 500)               # finished single elim
    _teams(ev, d, "singles", 6, 0, names, counter)
    db.create_bracket(d, "single_elim"); _play(d, rnd)
    d = division(ev, "Beginner Doubles", "doubles", 12, 600)             # ready to draw
    _teams(ev, d, "doubles", 4, 1, names, counter)
    d = division(ev, "Mixed Doubles 4.0", "doubles", 6, 800)             # ongoing round robin, 5 teams
    _teams(ev, d, "doubles", 5, 0, names, counter)
    db.create_bracket(d, "round_robin"); _play(d, rnd, upto=6)

    # 2) Another organizer, social-heavy contacts.
    ev = event("Negros Paddle Cup", "Feb 13, 2027", "Capitol Lagoon Courts, Bacolod",
               "Negros Paddlers",
               ["m.me/example.negrospaddlers", "tiktok.com/@example.negrospaddlers",
                "youtube.com/@example.negrospaddlers", "wa.me/639170002002", "paddlers@example.com"],
               "bank_transfer", "BPI 0000-1234-56 (Negros Paddlers Inc.). Send the receipt on Messenger.")
    d = division(ev, "Open Doubles", "doubles", 8, 1200)                 # finished double elim
    _teams(ev, d, "doubles", 6, 0, names, counter)
    db.create_bracket(d, "double_elim"); _play(d, rnd)
    d = division(ev, "3.0 Doubles", "doubles", 8, 800)                   # ongoing single elim
    _teams(ev, d, "doubles", 5, 2, names, counter)
    db.create_bracket(d, "single_elim"); _play(d, rnd, upto=2)
    d = division(ev, "Seniors 50+ Doubles", "doubles", 8, 700)           # only pending
    _teams(ev, d, "doubles", 0, 3, names, counter)

    # 3) A weekly in-person club night.
    ev = event("Thursday Club Night", "Every Thursday, 7 PM", "Barangay Taculing Gym",
               "Coach Mia Reyes", ["0918 000 2002", "viber.com/example.coachmia", "Ask at the gym front desk"],
               "in_person", "Pay at the front desk before your first game.")
    d = division(ev, "Club Singles", "singles", 8, 150)                  # ready to draw
    _teams(ev, d, "singles", 4, 2, names, counter, note="Paid cash")
    d = division(ev, "Club Doubles", "doubles", 6, 250)                  # ongoing single elim
    _teams(ev, d, "doubles", 4, 0, names, counter, note="Paid cash")
    db.create_bracket(d, "single_elim"); _play(d, rnd, upto=1)
    d = division(ev, "Ladder Singles", "singles", 4, 150)                # finished double round robin
    _teams(ev, d, "singles", 4, 0, names, counter, note="Paid cash")
    db.create_bracket(d, "double_round_robin"); _play(d, rnd)

    # 4) A past event: registration closed, everything finished.
    ev = event("New Year Rally", "Jan 3, 2027", "SM City Bacolod Event Center",
               "Barangay Sports Office", ["0917 000 3003", "x.com/example.brgysports"],
               "in_person", "Pay at the registration table.", open_=False)
    d = division(ev, "Rally Doubles", "doubles", 8, 300)
    _teams(ev, d, "doubles", 8, 0, names, counter, note="Paid cash")
    db.create_bracket(d, "single_elim"); _play(d, rnd)

    # 5) Just announced: no teams yet.
    ev = event("Summer Smash 2027", "Apr 10, 2027", "", "Pikol Bacolod Club",
               ["facebook.com/example.pikolclub"],
               "bank_transfer", "GCash 0917 000 1001 (Pikol Club).")
    division(ev, "Open Doubles", "doubles", 16, 900)

    # 6) A league three weeks in, and next season's league still taking sign-ups.
    out.append(seed_league(rnd, names))
    out.append(seed_upcoming_league(rnd, names))

    out.append(f"{counter[0]} teams. Admin: http://127.0.0.1:5000/admin")
    return out


LEAGUE_TEAMS = ["Dink Dynasty", "Kitchen Kings", "Net Ninjas", "Third Shot Squad",
                "Erne Express", "Lob City", "Paddle Pirates", "Volley Llamas", "Smash Bros Bacolod"]


LOGO_DIR = os.path.join(os.path.dirname(__file__), "static", "demo-logos")


def _demo_logo(team_name):
    """A made-up placeholder logo for a demo team (static/demo-logos/<slug>.png), or None."""
    slug = "-".join("".join(ch if ch.isalnum() else " " for ch in team_name.lower()).split())
    try:
        with open(os.path.join(LOGO_DIR, slug + ".png"), "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _game(rnd, closeness):
    """One game score: (winner points, loser points)."""
    loser = max(0, min(11, int(rnd.gauss(closeness, 2.2))))
    if loser >= 10:
        return rnd.choice([(12, 10), (13, 11), (13, 12)])
    if rnd.random() < 0.06:   # stopped by the time window
        return (rnd.randint(7, 10), rnd.randint(4, 6))
    return (11, loser)


UPCOMING_TEAMS = ["Dink Dynasty", "Kitchen Kings", "Net Ninjas", "Lob City", "Paddle Pirates",
                  "Smash Bros Bacolod"]


def seed_upcoming_league(rnd, names, approved=5, starts_in_days=21):
    """A league that hasn't started: sign-up open, `approved` teams in, one more waiting for
    approval, so there are free spots to try the public sign-up form."""
    start = (datetime.now() + timedelta(days=starts_in_days)).date()
    lid = db.add_league(
        "Pikol League Season 2", start_date=start.isoformat(),
        venue="Paglaum Sports Complex, Bacolod", checkin_time="6:00 PM",
        round1_time="6:30 PM", round2_time="8:00 PM", fee=15000,
        fee_note="Payable in two parts: before week 1 and by week 3.",
        prizes="Champion: ₱25,000\nRunner-up: ₱15,000\nThird place: ₱10,000",
        organizer="Pikol Bacolod Club",
        organizer_contact="0917 000 1001\nfacebook.com/example.pikolclub",
        is_public=1, is_open=1)
    for i, team in enumerate(UPCOMING_TEAMS[:approved + 1]):
        size = rnd.randint(6, 8)
        men = rnd.randint(3, size - 3)
        roster = [(names(), "M") for _ in range(men)] + [(names(), "F") for _ in range(size - men)]
        ref, err = db.register_league_team(
            lid, team, names(), f"season2-{i}@example.com", f"0917 000 {6000 + i:04d}", roster,
            by_admin=True, confirm=i < approved)
        assert ref, err
    for t in db.league_teams_of(lid, statuses=None):
        logo = _demo_logo(t["name"])
        if logo:
            db.save_team_logo(t["id"], logo)
    return f"League {lid}: Pikol League Season 2 (sign-up open)"


def seed_league(rnd, names, weeks_played=3, game_night=None):
    """A Pikol League with 8 approved teams (6 to 9 players each), the schedule made, and the
    first `weeks_played` weeks scored with lineups. One more team waits for approval."""
    start = game_night or (datetime.now() - timedelta(days=7 * weeks_played - 2)).date()
    lid = db.add_league(
        "Pikol League Season 1", start_date=start.isoformat(),
        venue="Paglaum Sports Complex, Bacolod", checkin_time="6:00 PM",
        round1_time="6:30 PM", round2_time="8:00 PM", fee=15000,
        fee_note="Payable in two parts: before week 1 and by week 3.",
        prizes="Champion: ₱25,000\nRunner-up: ₱15,000\nThird place: ₱10,000",
        organizer="Pikol Bacolod Club",
        organizer_contact="0917 000 1001\nfacebook.com/example.pikolclub",
        is_public=1, is_open=0)
    strength = {}
    for i, team in enumerate(LEAGUE_TEAMS):
        size = rnd.randint(6, 9)
        men = rnd.randint(3, size - 3)
        roster = [(names(), "M") for _ in range(men)] + [(names(), "F") for _ in range(size - men)]
        ref, err = db.register_league_team(
            lid, team, names(), f"league{i}@example.com", f"0917 000 {5000 + i:04d}", roster,
            by_admin=True, confirm=i < 8)
        assert ref, err
    for t in db.league_teams_of(lid, statuses=None):
        logo = _demo_logo(t["name"])
        if logo:
            db.save_team_logo(t["id"], logo)
    teams = db.league_teams_of(lid)
    for t in teams:
        strength[t["id"]] = rnd.random()
        db.set_league_team(t["id"], t["name"], t["contact_name"], t["contact_email"],
                           t["contact_phone"], paid1=True, paid2=rnd.random() < 0.5)
    db.make_league_schedule(lid, shuffle=True)
    roster = {t["id"]: t["players"] for t in teams}
    for tie in db.league_overview(lid)["ties"]:
        if tie["week"] > weeks_played:
            break
        edge = strength[tie["a"]] - strength[tie["b"]]
        games = []
        for _ in range(4):
            w, l = _game(rnd, 7 - abs(edge) * 4)
            games.append((w, l) if rnd.random() < 0.5 + edge / 2 else (l, w))
        lineup = {}
        for side in ("a", "b"):
            men = [p["id"] for p in roster[tie[side]] if p["gender"] == "M"]
            women = [p["id"] for p in roster[tie[side]] if p["gender"] == "F"]
            rnd.shuffle(men), rnd.shuffle(women)
            lineup[side] = {"WD": women[:2], "MD": men[:2], "XA": [men[0], women[0]],
                            "XB": [men[1], women[1]]}
        assert db.record_tie(lid, tie["id"], games, lineups={
            g: {"a": lineup["a"][g], "b": lineup["b"][g]} for g in ("WD", "MD", "XA", "XB")}) is None
    db.add_league_deduction(lid, teams[5]["id"], 2, 1, "No volunteer nominee")
    return f"League {lid}: Pikol League Season 1"


# ------------------------------------------------------------------ demo site (DEMO_MODE=1)
MARKER = "demo:seeded_at"   # asset that says "this database holds demo data", with the seed time
VERSION_KEY = "demo:seed_version"
# Bump when seed() changes, so a deploy re-seeds the demo at once instead of at the next daily reset.
SEED_VERSION = "2026-12-20-league"
DEFAULT_RESET_HOURS = 24


def reset_hours():
    """DEMO_RESET_HOURS from the environment (1 to 720), else 24. 0 turns the daily reset off."""
    try:
        h = int(db.secret("DEMO_RESET_HOURS", DEFAULT_RESET_HOURS))
    except ValueError:
        return DEFAULT_RESET_HOURS
    return h if 0 <= h <= 720 else DEFAULT_RESET_HOURS


def seeded_at():
    raw = db.get_asset(MARKER)
    try:
        return datetime.fromisoformat(raw.decode()) if raw else None
    except ValueError:
        return None


def ensure_fresh():
    """Fill an empty demo database with sample data, and start it over once the data is older
    than reset_hours(). Returns "seeded", "reset" or None (nothing to do).

    Safety: it only ever wipes a database that carries the demo marker. A database with events
    or leagues but no marker is real data (DEMO_MODE switched on by mistake), so it refuses to start."""
    with db.demo_lock():   # the other gunicorn worker waits here, then sees fresh data
        when = seeded_at()
        if when is None:
            if db.count_events() or db.list_leagues():
                raise RuntimeError("Not starting: DEMO_MODE is on but this database has events "
                                   "that are not demo data. Point DATABASE_URL at the demo database.")
            action = "seeded"
        else:
            hours = reset_hours()
            current = (db.get_asset(VERSION_KEY) or b"").decode(errors="replace") == SEED_VERSION
            if current and (not hours or db.now() - when < timedelta(hours=hours)):
                return None
            db.wipe_all()
            action = "reset"
        # Marker first: if seeding fails halfway, the next reset still knows it may wipe.
        db.save_asset(MARKER, db.now().isoformat().encode())
        db.save_asset(VERSION_KEY, SEED_VERSION.encode())
        seed()
        return action
