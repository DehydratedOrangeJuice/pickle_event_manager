"""Data layer. SQLite locally; set DATABASE_URL (e.g. Supabase Postgres) in production."""
import os
import random
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import (create_engine, MetaData, Table, Column, Index, Integer, String, Text,
                        DateTime, LargeBinary, ForeignKey, select, update, insert, delete, func, or_,
                        inspect, text, CheckConstraint)

import brackets as bk
import league as lg
import validate

DEFAULT_HOLD_HOURS = 24
DIVISION_FORMATS = ("doubles", "singles")  # players per team: 2 or 1
QR_PREFIX = "qr"            # payment QR assets are named "qr:<event_id>"
PAYMENT_MODES = ("bank_transfer", "in_person")  # bank transfer shows the event's QR; in person needs none
INACTIVE = ("expired", "rejected", "cancelled")  # statuses that don't hold a slot
STATUSES = ("pending", "confirmed", "rejected", "expired", "cancelled")
MAX_PENDING_PER_CONTACT = 3  # spam guard: pending entries one email/phone may hold per event
REF_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: easy to read out loud
REF_LENGTH = 8  # 31^8 ≈ 850 billion codes, not guessable

def secret(name, default=None):
    return os.environ.get(name, default)

def now():  # naive UTC
    return datetime.now(timezone.utc).replace(tzinfo=None)

meta = MetaData()
events = Table("events", meta,
    Column("id", Integer, primary_key=True),
    Column("name", String(200), nullable=False),
    Column("event_date", String(50)),
    Column("venue", String(200)),
    Column("hold_hours", Integer, default=DEFAULT_HOLD_HOURS),   # how long a pending registration holds its slot
    Column("is_open", Integer, default=1),
    Column("organizer", String(200)),           # person or club running the event
    Column("organizer_contact", Text),  # how teams reach them: one per line (phone, email, social page, link)
    Column("payment_mode", String(20), default="bank_transfer"),  # one of PAYMENT_MODES
    Column("payment_note", Text))  # bank: account name/number; in person: where and when to pay
divisions = Table("divisions", meta,
    Column("id", Integer, primary_key=True),
    Column("event_id", ForeignKey("events.id"), nullable=False),
    Column("name", String(200), nullable=False),
    Column("format", String(20), default="doubles"),  # doubles | singles
    Column("cap", Integer, default=16),                # max teams/players
    Column("fee", Integer, default=0))                 # display only
registrations = Table("registrations", meta,
    Column("id", Integer, primary_key=True),
    Column("ref", String(20), unique=True, nullable=False),
    Column("event_id", ForeignKey("events.id"), nullable=False),
    Column("division_id", ForeignKey("divisions.id"), nullable=False),
    Column("p1_name", String(200)), Column("p2_name", String(200)),  # p2 empty for singles
    Column("contact_email", String(254)), Column("contact_phone", String(50)),  # one team contact
    Column("status", String(20), default="pending"),  # pending|confirmed|rejected|expired|cancelled
    Column("created_at", DateTime), Column("hold_until", DateTime),
    Column("admin_note", Text),
    # Every page load expires old holds (status + hold_until), and most reads filter by event or division.
    Index("ix_registrations_status_hold", "status", "hold_until"),
    Index("ix_registrations_event", "event_id"),
    Index("ix_registrations_division", "division_id"))
Index("ix_divisions_event", divisions.c.event_id)
# Brackets are optional: a division has one only if the organizer draws it.
# New tables, so create_all adds them to an existing pikol.db without touching the others.
brackets = Table("brackets", meta,
    Column("id", Integer, primary_key=True),
    Column("division_id", ForeignKey("divisions.id"), nullable=False, unique=True),
    Column("format", String(20), nullable=False),     # one of brackets.FORMATS
    Column("size", Integer, nullable=False),          # first-round slots (power of two)
    Column("created_at", DateTime),
    Column("seeds", Text))                            # team ids in seed order, "12,7,30" (added 2026-12-20)
matches = Table("matches", meta,
    Column("id", Integer, primary_key=True),
    Column("bracket_id", ForeignKey("brackets.id"), nullable=False),  # indexed by ux_matches_slot
    Column("side", String(1), nullable=False),        # W winners/main, L losers, F grand final
    Column("round", Integer, nullable=False), Column("pos", Integer, nullable=False),
    Column("num", Integer),                           # match number shown to players; None for byes
    Column("src1_id", Integer), Column("src1_kind", String(1)),  # feeding match and W/L, or None
    Column("src2_id", Integer), Column("src2_kind", String(1)),  # for a draw slot
    Column("team1_id", Integer), Column("team2_id", Integer),    # registrations.id; worked out
    Column("winner_id", Integer),                     # recorded result (or the team through a bye)
    Column("score", String(60)),                      # points per game, team1 first: "11-7, 9-11, 11-5"
    Column("state", String(10)),                      # brackets.WAITING / READY / DONE / BYE / SKIPPED
    Index("ux_matches_slot", "bracket_id", "side", "round", "pos", unique=True))  # one match per slot
assets = Table("assets", meta,
    Column("name", String(50), primary_key=True), Column("data", LargeBinary))

def pg_url(url):
    """Point a Postgres URL at the psycopg2 driver in requirements.txt. Neon and Render hand out
    postgresql:// (or the older postgres://), and SQLAlchemy 2.1 reads a bare postgresql:// as the
    newer psycopg 3 driver, which isn't installed. Other URLs (SQLite) are returned unchanged."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url

_engine = None
def engine():
    global _engine
    if _engine is None:
        url = secret("DATABASE_URL", "sqlite:///pikol.db")
        eng = create_engine(pg_url(url), pool_pre_ping=True, pool_recycle=300)
        _setup_schema(eng)
        _engine = eng
    return _engine

SCHEMA_LOCK = 72417  # any fixed number; names the Postgres advisory lock below

def _setup_schema(eng):
    """Create missing tables, columns and indexes. On Postgres the gunicorn workers take turns
    (an advisory lock), so two workers starting on an empty database can't both create a table."""
    if eng.dialect.name != "postgresql":
        meta.create_all(eng)
        _ensure_columns(eng)
        _ensure_indexes(eng)
        return
    with eng.connect() as lock:
        lock.execute(text("SELECT pg_advisory_lock(:k)"), {"k": SCHEMA_LOCK})
        try:
            meta.create_all(eng)
            _ensure_columns(eng)
            _ensure_indexes(eng)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": SCHEMA_LOCK})
            lock.commit()

def _ensure_columns(eng):
    """create_all skips tables that already exist, so add any nullable column a newer version
    of the app introduced (e.g. brackets.seeds). Never drops or changes a column."""
    insp = inspect(eng)
    # Postgres: IF NOT EXISTS, so two gunicorn workers starting at once can't trip over each other.
    guard = "IF NOT EXISTS " if eng.dialect.name == "postgresql" else ""
    with eng.begin() as c:
        for table in meta.sorted_tables:
            have = {col["name"] for col in insp.get_columns(table.name)}
            for col in table.columns:  # names come from the table definitions above, never from input
                if col.name not in have and col.nullable and not col.primary_key:
                    c.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {guard}{col.name} "
                                   f"{col.type.compile(eng.dialect)}"))

def _ensure_indexes(eng):
    """create_all skips tables that already exist, indexes included, so add any missing ones."""
    for table in meta.sorted_tables:
        for ix in table.indexes:
            ix.create(eng, checkfirst=True)

def reset_local():
    """Delete every table and start empty. Local SQLite only: refuses when DATABASE_URL is set."""
    if secret("DATABASE_URL"):
        raise RuntimeError("DATABASE_URL is set; refusing to wipe a real database.")
    eng = engine()
    meta.drop_all(eng)
    meta.create_all(eng)

DEMO_LOCK = 72418  # names the advisory lock that lets one worker at a time reset the demo

def wipe_all():
    """Delete every row in every table (the demo site's daily reset). Callers must check
    first that the database holds only demo data: see demo.ensure_fresh."""
    with engine().begin() as c:
        for table in reversed(meta.sorted_tables):
            c.execute(delete(table))

class demo_lock:
    """Postgres: one gunicorn worker at a time may check or reset the demo data. SQLite: no-op."""
    def __enter__(self):
        eng = engine()
        self.conn = None
        if eng.dialect.name == "postgresql":
            self.conn = eng.connect()
            self.conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": DEMO_LOCK})
        return self

    def __exit__(self, *exc):
        if self.conn is not None:
            self.conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": DEMO_LOCK})
            self.conn.commit()
            self.conn.close()

def count_events():
    with engine().connect() as c:
        return c.execute(select(func.count()).select_from(events)).scalar()

def _row(conn, table, row_id):
    """One row of `table` by primary key as a dict, or None."""
    r = conn.execute(select(table).where(table.c.id == row_id)).mappings().first()
    return dict(r) if r else None

def _expire(conn):
    conn.execute(update(registrations)
                 .where(registrations.c.status == "pending", registrations.c.hold_until < now())
                 .values(status="expired"))

def _taken(conn, division_id):
    return conn.execute(select(func.count()).select_from(registrations).where(
        registrations.c.division_id == division_id,
        registrations.c.status.in_(["pending", "confirmed"]))).scalar()

def _lock_division(conn, division_id):
    """The division row, locked until the transaction ends (Postgres), so two sign-ups
    for the last slot can't both get in. SQLite already lets only one writer in at a time."""
    r = conn.execute(select(divisions).where(divisions.c.id == division_id)
                     .with_for_update()).mappings().first()
    return dict(r) if r else None

# ---- events / divisions ----
def add_event(name, date, venue, hold_hours=DEFAULT_HOLD_HOURS, payment_note=None,
              organizer=None, organizer_contact=None, payment_mode="bank_transfer"):
    """Returns the new event's id."""
    if payment_mode not in PAYMENT_MODES:
        raise ValueError(f"payment_mode must be one of {PAYMENT_MODES}")
    with engine().begin() as c:
        res = c.execute(insert(events).values(name=name, event_date=date, venue=venue,
                                              hold_hours=hold_hours or DEFAULT_HOLD_HOURS, is_open=1,
                                              payment_note=payment_note, organizer=organizer,
                                              organizer_contact=organizer_contact,
                                              payment_mode=payment_mode))
        return res.inserted_primary_key[0]

def new_ref():
    return "PK-" + "".join(secrets.choice(REF_ALPHABET) for _ in range(REF_LENGTH))

def get_event(event_id):
    with engine().connect() as c:
        return _row(c, events, event_id)

def get_division(div_id):
    with engine().connect() as c:
        return _row(c, divisions, div_id)

def set_event(event_id, **vals):
    """Switching an event to in-person payment deletes its QR."""
    if "payment_mode" in vals and vals["payment_mode"] not in PAYMENT_MODES:
        raise ValueError(f"payment_mode must be one of {PAYMENT_MODES}")
    with engine().begin() as c:
        if vals.get("payment_mode") == "in_person":
            c.execute(delete(assets).where(assets.c.name == _event_qr_name(event_id)))
        c.execute(update(events).where(events.c.id == event_id).values(**vals))

def add_division(event_id, name, fmt, cap, fee):
    """Returns the new division's id."""
    if fmt not in DIVISION_FORMATS:
        raise ValueError(f"format must be one of {DIVISION_FORMATS}")
    with engine().begin() as c:
        res = c.execute(insert(divisions).values(event_id=event_id, name=name, format=fmt, cap=cap, fee=fee))
        return res.inserted_primary_key[0]

def set_division(div_id, **vals):
    """Save division details. The cap can't go below the teams already holding a slot.
    Returns an error string or None."""
    with engine().begin() as c:
        if "cap" in vals:
            _expire(c)
            if not _lock_division(c, div_id):
                return "Division not found."
            taken = _taken(c, div_id)
            if vals["cap"] < taken:
                return (f"{taken} teams already hold a slot in this division, so the cap can't go "
                        f"below {taken}. Reject or cancel entries first.")
        c.execute(update(divisions).where(divisions.c.id == div_id).values(**vals))
    return None

def list_events(open_only=False):
    q = select(events).order_by(events.c.id.desc())
    if open_only:
        q = q.where(events.c.is_open == 1)
    with engine().connect() as c:
        return [dict(r) for r in c.execute(q).mappings()]

def division_taken(div_id):
    """How many slots a division has filled (confirmed + unexpired pending)."""
    with engine().begin() as c:
        _expire(c)
        return _taken(c, div_id)

def list_divisions(event_id):
    with engine().begin() as c:
        _expire(c)
        rows = [dict(r) for r in c.execute(
            select(divisions).where(divisions.c.event_id == event_id).order_by(divisions.c.id)).mappings()]
        taken = dict(c.execute(
            select(registrations.c.division_id, func.count())
            .where(registrations.c.event_id == event_id,
                   registrations.c.status.in_(["pending", "confirmed"]))
            .group_by(registrations.c.division_id)).all())
        for r in rows:
            r["taken"] = taken.get(r["id"], 0)
            r["left"] = max(r["cap"] - r["taken"], 0)
        return rows

# ---- registrations ----
def _check_cap(c, division_id, msg):
    dv = _lock_division(c, division_id)
    if not dv or _taken(c, division_id) >= dv["cap"]:
        return msg
    return None

def register(event_id, division_id, p1_name, contact_email, contact_phone, p2_name=None,
             by_admin=False, paid=False, note=None):
    """One team contact (email + phone) per registration; other players give names only.
    by_admin: the organizer adds the team (works while registration is closed, no
    per-contact limit); paid=True confirms it straight away instead of holding it.
    The division cap always applies. Returns (ref, None) on success or (None, error message)."""
    p1_name, err = validate.person_name(p1_name)
    if err or not p1_name:
        return None, err or "Please enter the player's name."
    p2_name, err = validate.person_name(p2_name)
    if err:
        return None, "Partner: " + err[0].lower() + err[1:]
    contact_email, err = validate.email(contact_email)
    if err:
        return None, err
    contact_phone, err = validate.phone(contact_phone)
    if err:
        return None, err
    if p2_name and p2_name.casefold() == p1_name.casefold():
        return None, "The two players need different names."
    note = validate.text(note, 500) or None
    with engine().begin() as c:
        _expire(c)
        ev = _row(c, events, event_id)
        dv = _lock_division(c, division_id)
        if not ev or not dv or not (ev["is_open"] or by_admin):
            return None, "Registration is closed for this event."
        if dv["event_id"] != ev["id"]:
            return None, "That division is not part of this event."
        if dv["format"] == "doubles" and not p2_name:
            return None, "Doubles needs a partner's name."
        if dv["format"] == "singles":
            p2_name = None
        if _taken(c, division_id) >= dv["cap"]:
            return None, ("This division is full. Raise its cap first." if by_admin
                          else "Sorry, this division just filled up.")
        same_contact = c.execute(select(func.count()).select_from(registrations).where(
            registrations.c.event_id == event_id, registrations.c.status == "pending",
            or_(func.lower(registrations.c.contact_email) == contact_email.lower(),
                registrations.c.contact_phone == contact_phone))).scalar()
        if same_contact >= MAX_PENDING_PER_CONTACT and not by_admin:
            return None, ("This contact already has several unpaid entries for this event. "
                          "Please pay for those first, or contact the organizer.")
        ref = new_ref()
        while c.execute(select(registrations.c.id).where(registrations.c.ref == ref)).first():
            ref = new_ref()  # practically never happens, but a repeat would be a server error
        c.execute(insert(registrations).values(
            ref=ref, event_id=event_id, division_id=division_id,
            p1_name=p1_name, p2_name=p2_name,
            contact_email=contact_email, contact_phone=contact_phone,
            status="confirmed" if paid else "pending", created_at=now(), admin_note=note,
            hold_until=now() + timedelta(hours=ev["hold_hours"] or DEFAULT_HOLD_HOURS)))
        return ref, None

def get_by_ref(ref):
    # Only a well-formed code reaches the query: Postgres refuses a NUL byte in a string.
    ref = validate.ref_code(ref)
    if not ref:
        return None
    with engine().begin() as c:
        _expire(c)
        r = c.execute(select(registrations, divisions.c.name.label("division"),
                             divisions.c.fee, events.c.name.label("event"))
                      .join(divisions, divisions.c.id == registrations.c.division_id)
                      .join(events, events.c.id == registrations.c.event_id)
                      .where(registrations.c.ref == ref)).mappings().first()
        return dict(r) if r else None

def list_registrations(event_id):
    with engine().begin() as c:
        _expire(c)
        rows = c.execute(select(registrations, divisions.c.name.label("division"))
                         .join(divisions, divisions.c.id == registrations.c.division_id)
                         .where(registrations.c.event_id == event_id)
                         .order_by(registrations.c.created_at)).mappings()
        return [dict(r) for r in rows]

def status_counts():
    """{event_id: {status: count}} for all events, in one query."""
    with engine().begin() as c:
        _expire(c)
        out = {}
        for ev_id, status, n in c.execute(
                select(registrations.c.event_id, registrations.c.status, func.count())
                .group_by(registrations.c.event_id, registrations.c.status)):
            out.setdefault(ev_id, {})[status] = n
        return out

def set_status(reg_id, status, note=None):
    """Returns an error string or None.
    Moving an expired/rejected/cancelled entry back to pending or confirmed re-checks the cap."""
    if status not in STATUSES:
        return "Unknown status."
    with engine().begin() as c:
        _expire(c)
        r = _row(c, registrations, reg_id)
        if not r:
            return "Registration not found."
        if status in ("pending", "confirmed") and r["status"] in INACTIVE:
            err = _check_cap(c, r["division_id"],
                             "Division is full; raise the cap or reject someone first.")
            if err:
                return err
        vals = {"status": status}
        if status == "pending" and (r["status"] != "pending" or r["hold_until"] is None):
            # A fresh hold, or the old (long past) deadline would expire it on the next page load.
            ev = _row(c, events, r["event_id"])
            vals["hold_until"] = now() + timedelta(hours=(ev and ev["hold_hours"]) or DEFAULT_HOLD_HOURS)
        if note is not None:
            vals["admin_note"] = note
        c.execute(update(registrations).where(registrations.c.id == reg_id).values(**vals))
    return None

MAX_HOLD_HOURS = 720  # 30 days

def extend_hold(reg_id, hours):
    """Give a pending entry more time, or revive an expired/rejected/cancelled one as pending.
    Reviving re-checks the cap. Confirmed entries are left alone. Returns an error string or None."""
    if not isinstance(hours, int) or not 1 <= hours <= MAX_HOLD_HOURS:
        return f"A hold can be 1 to {MAX_HOLD_HOURS} hours."
    with engine().begin() as c:
        _expire(c)
        r = _row(c, registrations, reg_id)
        if not r:
            return "Registration not found."
        if r["status"] == "confirmed":
            return "Already confirmed; no hold to extend."
        if r["status"] in INACTIVE:
            err = _check_cap(c, r["division_id"],
                             f"Division is full; can't revive a {r['status']} entry.")
            if err:
                return err
        c.execute(update(registrations).where(registrations.c.id == reg_id)
                  .values(status="pending", hold_until=now() + timedelta(hours=hours)))
    return None

# ---- assets (payment QR) ----
# Each bank-transfer event has its own QR (asset "qr:<event_id>"). There is no site-wide QR:
# events can be run by different organizers, so one shared QR would send money to the wrong person.
def save_asset(name, data):
    with engine().begin() as c:
        c.execute(delete(assets).where(assets.c.name == name))
        c.execute(insert(assets).values(name=name, data=data))

def get_asset(name):
    with engine().connect() as c:
        r = c.execute(select(assets.c.data).where(assets.c.name == name)).first()
        return bytes(r[0]) if r else None

def _event_qr_name(event_id):
    return f"{QR_PREFIX}:{int(event_id)}"

def save_event_qr(event_id, data):
    save_asset(_event_qr_name(event_id), data)

def delete_event_qr(event_id):
    with engine().begin() as c:
        c.execute(delete(assets).where(assets.c.name == _event_qr_name(event_id)))

def has_event_qr(event_id):
    """True if the event has a QR, without loading the image bytes."""
    with engine().connect() as c:
        return c.execute(select(assets.c.name).where(assets.c.name == _event_qr_name(event_id))).first() is not None

def get_event_qr(event_id):
    """The event's payment QR, or None. In-person events never have one."""
    return get_asset(_event_qr_name(event_id))


# ---- brackets ----
def team_name(r):
    return r["p1_name"] + (f" & {r['p2_name']}" if r.get("p2_name") else "")

def confirmed_teams(division_id):
    """Confirmed entries of a division, oldest first. These are the teams a bracket can use."""
    with engine().begin() as c:
        _expire(c)
        rows = c.execute(select(registrations.c.id, registrations.c.p1_name, registrations.c.p2_name)
                         .where(registrations.c.division_id == division_id,
                                registrations.c.status == "confirmed")
                         .order_by(registrations.c.created_at, registrations.c.id)).mappings()
        return [dict(r, name=team_name(r)) for r in rows]

def bracket_formats(event_id):
    """{division_id: format} for the divisions of an event that have a bracket."""
    with engine().connect() as c:
        return dict(c.execute(select(brackets.c.division_id, brackets.c.format)
                              .join(divisions, divisions.c.id == brackets.c.division_id)
                              .where(divisions.c.event_id == event_id)).all())

def _as_bk(m):
    """A matches row in the shape brackets.resolve() wants."""
    key = (m["side"], m["round"], m["pos"])
    return {"id": m["id"], "key": key, "side": m["side"], "round": m["round"], "pos": m["pos"],
            "src1": None, "src2": None, "team1": m["team1_id"], "team2": m["team2_id"],
            "winner": m["winner_id"], "num": m["num"], "score": m["score"], "state": m["state"],
            "_src": ((m["src1_id"], m["src1_kind"]), (m["src2_id"], m["src2_kind"]))}

def _load(c, bracket_id):
    rows = [dict(r) for r in c.execute(select(matches).where(matches.c.bracket_id == bracket_id)
                                       .order_by(matches.c.id)).mappings()]
    ms = [_as_bk(r) for r in rows]
    key_of = {m["id"]: m["key"] for m in ms}
    for m in ms:
        for i, (sid, kind) in enumerate(m.pop("_src"), start=1):
            m[f"src{i}"] = (key_of[sid], kind) if sid else None
        m["_saved"] = (m["team1"], m["team2"], m["winner"], m["state"], m["score"])  # as stored
    return ms

def _seeds(b):
    """A brackets row's seed list (team ids, best first), or None for brackets drawn before seeds were kept."""
    try:
        return [int(x) for x in (b["seeds"] or "").split(",") if x] or None
    except ValueError:
        return None

def _resolve_and_save(c, ms, seeds):
    """Work out every match from the draw and the recorded results, and save what changed."""
    champion = bk.resolve(ms, seeds)
    for m in ms:
        if m["state"] != bk.DONE:
            m["score"] = None
        if (m["team1"], m["team2"], m["winner"], m["state"], m["score"]) != m["_saved"]:
            c.execute(update(matches).where(matches.c.id == m["id"]).values(
                team1_id=m["team1"], team2_id=m["team2"], winner_id=m["winner"],
                state=m["state"], score=m["score"]))
    return champion

def create_bracket(division_id, fmt, team_ids=None, shuffle=False):
    """Draw a bracket for a division from its confirmed teams. `team_ids` is the seeding,
    best first (default: registration order); `shuffle` makes it a random draw.
    Returns (bracket_id, None) or (None, error message)."""
    if fmt not in bk.FORMATS:
        return None, "Choose a bracket format."
    with engine().begin() as c:
        # Locked first, so the teams checked are the teams drawn: a team rejected or a second
        # draw at the same moment waits for this one.
        if not _lock_division(c, division_id):
            return None, "Division not found."
        if c.execute(select(brackets.c.id).where(brackets.c.division_id == division_id)).first():
            return None, "This division already has a bracket. Delete it first to draw again."
        _expire(c)
        confirmed = [r[0] for r in c.execute(
            select(registrations.c.id).where(registrations.c.division_id == division_id,
                                             registrations.c.status == "confirmed")
            .order_by(registrations.c.created_at, registrations.c.id))]
        team_ids = list(confirmed if team_ids is None else team_ids)
        if len(set(team_ids)) != len(team_ids) or set(team_ids) - set(confirmed):
            return None, "Only confirmed teams of this division can be in the bracket, once each."
        if len(team_ids) < bk.MIN_TEAMS[fmt]:
            return None, f"{bk.FORMATS[fmt]} needs at least {bk.MIN_TEAMS[fmt]} confirmed teams."
        if len(team_ids) > bk.MAX_TEAMS_BY_FORMAT[fmt]:
            return None, f"{bk.FORMATS[fmt]} can have at most {bk.MAX_TEAMS_BY_FORMAT[fmt]} teams."
        if shuffle:
            random.SystemRandom().shuffle(team_ids)
        plan = bk.build(fmt, team_ids)
        nums = bk.number(plan)
        bid = c.execute(insert(brackets).values(division_id=division_id, format=fmt,
                                                size=bk.bracket_size(len(team_ids)),
                                                seeds=",".join(map(str, team_ids)),
                                                created_at=now())).inserted_primary_key[0]
        ids = {}
        for m in plan:
            vals = {"bracket_id": bid, "side": m["side"], "round": m["round"], "pos": m["pos"],
                    "team1_id": m["team1"], "team2_id": m["team2"], "num": nums.get(m["key"])}
            for i in (1, 2):
                src = m[f"src{i}"]
                if src:
                    vals[f"src{i}_id"], vals[f"src{i}_kind"] = ids[src[0]], src[1]
            ids[m["key"]] = c.execute(insert(matches).values(**vals)).inserted_primary_key[0]
        _resolve_and_save(c, _load(c, bid), team_ids)
        return bid, None

def get_bracket(division_id):
    """The division's bracket, or None: {id, format, size, created_at, matches, teams, champion}.
    `teams` maps registration id to the team's display name (names only, never contacts)."""
    with engine().connect() as c:  # read only
        b = c.execute(select(brackets).where(brackets.c.division_id == division_id)).mappings().first()
        if not b:
            return None
        b = dict(b)
        ms = _load(c, b["id"])
        seeds = _seeds(b)
        champion = bk.resolve(ms, seeds)
        ids = {t for m in ms for t in (m["team1"], m["team2"]) if t}
        ids |= {t for m in ms for t in [m["winner"]] if t}
        rows = c.execute(select(registrations.c.id, registrations.c.p1_name, registrations.c.p2_name)
                         .where(registrations.c.id.in_(ids))).mappings() if ids else []
        teams = {r["id"]: team_name(r) for r in rows}
        num_of = {m["key"]: m["num"] for m in ms}
        for m in ms:
            for i in (1, 2):
                src = m[f"src{i}"]
                m[f"from{i}"] = (src[1], num_of.get(src[0])) if src else None
            m["games"] = bk.games_of(m)
        table = bk.standings(ms, seeds) if b["format"] in bk.ROUND_ROBINS else None
        b.update(matches=ms, teams=teams, champion=champion, standings=table,
                 played=sum(m["state"] == bk.DONE for m in ms),
                 to_play=sum(m["state"] in (bk.READY, bk.WAITING) for m in ms))
        return b

def division_overview(event_id, divs, regs):
    """What the admin event page needs per division: (pending counts, bracket formats, states).
    State is "ready" (2+ confirmed teams, no bracket yet), "ongoing" (bracket drawn, no
    champion) or "finished"; divisions with neither are left out."""
    pending = {d["id"]: 0 for d in divs}
    confirmed = dict(pending)
    for r in regs:
        if r["status"] == "pending":
            pending[r["division_id"]] += 1
        elif r["status"] == "confirmed":
            confirmed[r["division_id"]] += 1
    formats, champions = {}, {}
    with engine().connect() as c:
        for b in c.execute(
                select(brackets.c.division_id, brackets.c.format, brackets.c.id, brackets.c.seeds)
                .join(divisions, divisions.c.id == brackets.c.division_id)
                .where(divisions.c.event_id == event_id)).mappings().all():
            formats[b["division_id"]] = b["format"]
            champions[b["division_id"]] = bk.resolve(_load(c, b["id"]), _seeds(b))
    states = {}
    for div_id, n in confirmed.items():
        if div_id in formats:
            states[div_id] = "finished" if champions.get(div_id) else "ongoing"
        elif n >= 2:
            states[div_id] = "ready"
    return pending, formats, states

def in_bracket(reg_id):
    """True if the registration plays in a drawn bracket."""
    with engine().connect() as c:
        return c.execute(select(matches.c.id).where(
            or_(matches.c.team1_id == reg_id, matches.c.team2_id == reg_id)).limit(1)).first() is not None

def delete_bracket(division_id):
    with engine().begin() as c:
        b = c.execute(select(brackets.c.id).where(brackets.c.division_id == division_id)).first()
        if b:
            c.execute(delete(matches).where(matches.c.bracket_id == b[0]))
            c.execute(delete(brackets).where(brackets.c.id == b[0]))

def _match_in(c, division_id, match_id):
    """(resolved matches, the match, seeds) if the match belongs to the division's bracket."""
    # Locked, so two results saved at the same moment can't overwrite each other's updates.
    b = c.execute(select(brackets.c.id, brackets.c.seeds).where(brackets.c.division_id == division_id)
                  .with_for_update()).mappings().first()
    if not b:
        return None, None, None
    ms, seeds = _load(c, b["id"]), _seeds(b)
    bk.resolve(ms, seeds)
    return ms, next((x for x in ms if x["id"] == match_id), None), seeds

def _later_result(ms, m):
    """True if a match fed by `m` already has a recorded result."""
    return any(x["state"] == bk.DONE and any(s and s[0] == m["key"] for s in (x["src1"], x["src2"]))
               for x in ms)

def record_result(division_id, match_id, winner_slot, score=None):
    """Record who won (slot 1 or 2) and an optional score: points per game, team1 first,
    as text ("11-7, 9-11, 11-5") or pairs ([(11, 7), (9, 11), (11, 5)]). With a score the
    games won decide the winner, so winner_slot may be None; a winner_slot that disagrees
    with the score is refused. winner_slot None and no score on a played match keeps the
    winner and removes the score. Returns an error string or None."""
    if isinstance(score, str):
        score = validate.text(score, 200)
        if len(score) > 60:
            return "That score is too long. Write points per game, e.g. 11-7, 9-11, 11-5."
    elif score is not None and not isinstance(score, (list, tuple)):
        return "Write the score as points per game."
    games, err = bk.parse_score(score)
    if err:
        return err
    by_score = bk.score_winner(games)
    if games and by_score is None:
        return "The games are level. Add the deciding game."
    if winner_slot is not None and winner_slot not in (1, 2):
        return "Tap the team that won."
    with engine().begin() as c:
        ms, m, seeds = _match_in(c, division_id, match_id)
        if not m:
            return "Match not found."
        if m["state"] not in (bk.READY, bk.DONE):
            return "This match can't take a result yet."
        if by_score and winner_slot and by_score != winner_slot:
            if games != bk.games_of(m):
                return "The score shows the other team winning. Check the score, or tap the other team."
            games = []  # a tap on the other team, sent with the old score: the old score goes
        winner_slot = winner_slot or by_score
        if winner_slot is None:
            if m["state"] != bk.DONE:
                return "Tap the team that won, or enter the score."
            winner_slot = 1 if m["winner"] == m["team1"] else 2
        winner = m[f"team{winner_slot}"]
        if m["state"] == bk.DONE and winner != m["winner"] and _later_result(ms, m):
            return "A later match already has a result. Clear that one first."
        m["winner"], m["score"] = winner, bk.format_score(games)
        _resolve_and_save(c, ms, seeds)
    return None

def clear_result(division_id, match_id):
    """Undo a result. Refused while a later match fed by this one has a result."""
    with engine().begin() as c:
        ms, m, seeds = _match_in(c, division_id, match_id)
        if not m:
            return "Match not found."
        if m["state"] != bk.DONE:
            return "This match has no result to clear."
        if _later_result(ms, m):
            return "A later match already has a result. Clear that one first."
        m["winner"] = m["score"] = None
        _resolve_and_save(c, ms, seeds)
    return None

# ---- leagues (league.py holds the rules) ----
# A league is separate from events: its own teams with rosters, a fixed 8 week schedule of
# ties (4 games each), standings and week 8 playoffs. New tables only; nothing above changes.
GENDERS = ("M", "F")
TEAM_STATUSES = ("pending", "confirmed", "rejected", "withdrawn")
MAX_LEAGUE_SIGNUPS = 24   # spam guard: pending + confirmed teams one league takes
LOGO_PREFIX = "logo"      # team logo assets are named "logo:<team id>"
MAX_ROSTER = 20   # most players a league roster can have (form rows follow roster_max)
LEAGUE_DEFAULTS = {"roster_min": 6, "roster_max": 10, "min_men": 3, "min_women": 3,
                   "checkin_time": "6:00 PM", "round1_time": "6:30 PM", "round2_time": "8:00 PM"}
leagues = Table("leagues", meta,
    Column("id", Integer, primary_key=True),
    Column("name", String(200), nullable=False),
    Column("start_date", String(10)),                 # week 1 game night, YYYY-MM-DD
    Column("venue", String(200)),
    Column("checkin_time", String(20)), Column("round1_time", String(20)),
    Column("round2_time", String(20)),                # shown only, e.g. "6:30 PM"
    Column("roster_min", Integer), Column("roster_max", Integer),
    Column("min_men", Integer), Column("min_women", Integer),
    Column("fee", Integer),                           # per team, display only
    Column("fee_note", Text),                         # e.g. how the fee is split
    Column("prizes", Text),                           # one per line, shown on the league page
    Column("organizer", String(200)), Column("organizer_contact", Text),
    Column("is_public", Integer, default=0),          # shown on /league
    Column("is_open", Integer, default=0),            # team sign-up open
    Column("deciders", Text),                         # team ids in deciding-game order, "4,7"
    Column("created_at", DateTime),
    # Last line of defence; forms.league_form gives the friendly messages.
    CheckConstraint("is_public IN (0, 1) AND is_open IN (0, 1)", name="ck_leagues_flags"),
    CheckConstraint(f"roster_min BETWEEN 1 AND {MAX_ROSTER} AND roster_max BETWEEN 1 AND {MAX_ROSTER}"
                    " AND roster_min <= roster_max", name="ck_leagues_roster"),
    CheckConstraint(f"min_men BETWEEN 0 AND {MAX_ROSTER} AND min_women BETWEEN 0 AND {MAX_ROSTER}"
                    " AND min_men + min_women <= roster_max", name="ck_leagues_genders"),
    CheckConstraint("fee BETWEEN 0 AND 10000000", name="ck_leagues_fee"))
league_teams = Table("league_teams", meta,
    Column("id", Integer, primary_key=True),
    Column("league_id", ForeignKey("leagues.id"), nullable=False),
    Column("ref", String(20), unique=True),           # reference code, same look as registrations
    Column("status", String(20), default="pending"),  # pending | confirmed | rejected | withdrawn
    Column("num", Integer),                           # team number 1-8, given when the schedule is made
    Column("name", String(100), nullable=False),
    Column("contact_name", String(200)),              # captain; admin only, never public
    Column("contact_email", String(254)), Column("contact_phone", String(50)),
    Column("paid1", Integer, default=0), Column("paid2", Integer, default=0),  # fee instalments
    Column("note", Text),                             # organizer's note, admin only
    Column("created_at", DateTime),
    CheckConstraint("status IN ('pending', 'confirmed', 'rejected', 'withdrawn')", name="ck_league_teams_status"),
    CheckConstraint(f"num BETWEEN 1 AND {lg.TEAMS}", name="ck_league_teams_num"),
    CheckConstraint("paid1 IN (0, 1) AND paid2 IN (0, 1)", name="ck_league_teams_paid"),
    Index("ux_league_teams_num", "league_id", "num", unique=True),
    Index("ix_league_teams_league", "league_id"))
league_players = Table("league_players", meta,
    Column("id", Integer, primary_key=True),
    Column("team_id", ForeignKey("league_teams.id"), nullable=False),
    Column("name", String(100), nullable=False),
    Column("gender", String(1), nullable=False),      # M | F
    CheckConstraint("gender IN ('M', 'F')", name="ck_league_players_gender"),
    Index("ix_league_players_team", "team_id"))
_GAME_COLS = [f"{g.lower()}_{s}" for g in lg.GAMES for s in ("a", "b")]
league_ties = Table("league_ties", meta,
    Column("id", Integer, primary_key=True),
    Column("league_id", ForeignKey("leagues.id"), nullable=False),
    Column("week", Integer, nullable=False), Column("round", Integer, nullable=False),
    Column("court", Integer, nullable=False),
    Column("stage", String(20), nullable=False),      # league.STAGES
    Column("team_a", Integer), Column("team_b", Integer),  # league_teams.id; playoff round 2 fills in
    *[Column(name, Integer) for name in _GAME_COLS],  # points per game, None = not played yet
    Column("decider", Integer),                       # team that won a deciding game (playoffs)
    *[CheckConstraint(f"{name} BETWEEN 0 AND {lg.CAP}", name=f"ck_league_ties_{name}") for name in _GAME_COLS],
    CheckConstraint(f"week BETWEEN 1 AND {lg.PLAYOFF_WEEK}", name="ck_league_ties_week"),
    Index("ux_league_ties_slot", "league_id", "week", "round", "court", unique=True))
# Who played each game, kept for disputes: two players per side per game (optional).
league_lineups = Table("league_lineups", meta,
    Column("id", Integer, primary_key=True),
    Column("tie_id", ForeignKey("league_ties.id"), nullable=False),
    Column("game", String(2), nullable=False),        # league.GAMES
    CheckConstraint("game IN (" + ", ".join(f"'{g}'" for g in lg.GAMES) + ")", name="ck_league_lineups_game"),
    Column("team_id", Integer, nullable=False),
    Column("player_id", Integer, nullable=False),
    Index("ix_league_lineups_tie", "tie_id"))
league_deductions = Table("league_deductions", meta,
    Column("id", Integer, primary_key=True),
    Column("league_id", ForeignKey("leagues.id"), nullable=False),
    Column("team_id", Integer, nullable=False),
    Column("week", Integer, nullable=False),
    Column("points", Integer, nullable=False),
    Column("note", String(200)),
    CheckConstraint(f"week BETWEEN 1 AND {lg.PLAYOFF_WEEK} AND points BETWEEN 1 AND 10",
                    name="ck_league_deductions_range"))

LEAGUE_FIELDS = ("name", "start_date", "venue", "checkin_time", "round1_time", "round2_time",
                 "roster_min", "roster_max", "min_men", "min_women", "fee", "fee_note", "prizes",
                 "organizer", "organizer_contact", "is_public", "is_open")

def add_league(name, **vals):
    """Returns the new league's id. Values are checked by forms.league_form."""
    vals = {k: v for k, v in vals.items() if k in LEAGUE_FIELDS}
    for k, v in LEAGUE_DEFAULTS.items():
        vals.setdefault(k, v)
    with engine().begin() as c:
        return c.execute(insert(leagues).values(name=name, created_at=now(), **vals)
                         ).inserted_primary_key[0]

def has_public_league():
    with engine().connect() as c:
        return c.execute(select(leagues.c.id).where(leagues.c.is_public == 1).limit(1)).first() is not None

def get_league(league_id):
    with engine().connect() as c:
        return _row(c, leagues, league_id)

def set_league(league_id, **vals):
    vals = {k: v for k, v in vals.items() if k in LEAGUE_FIELDS}
    with engine().begin() as c:
        c.execute(update(leagues).where(leagues.c.id == league_id).values(**vals))

def list_leagues(public_only=False):
    q = select(leagues).order_by(leagues.c.id.desc())
    if public_only:
        q = q.where(leagues.c.is_public == 1)
    with engine().connect() as c:
        return [dict(r) for r in c.execute(q).mappings()]

def delete_league(league_id):
    """Delete a league with its teams, players, schedule and deductions."""
    with engine().begin() as c:
        team_ids = select(league_teams.c.id).where(league_teams.c.league_id == league_id)
        tie_ids = select(league_ties.c.id).where(league_ties.c.league_id == league_id)
        for tid in c.execute(team_ids).scalars().all():
            c.execute(delete(assets).where(assets.c.name == f"{LOGO_PREFIX}:{tid}"))
        c.execute(delete(league_lineups).where(league_lineups.c.tie_id.in_(tie_ids)))
        c.execute(delete(league_players).where(league_players.c.team_id.in_(team_ids)))
        for t in (league_ties, league_deductions, league_teams):
            c.execute(delete(t).where(t.c.league_id == league_id))
        c.execute(delete(leagues).where(leagues.c.id == league_id))

def _lock_league(c, league_id):
    """The league row, locked until the transaction ends (Postgres), so two admins saving at
    once take turns."""
    r = c.execute(select(leagues).where(leagues.c.id == league_id).with_for_update()
                  ).mappings().first()
    return dict(r) if r else None

def _has_schedule(c, league_id):
    return c.execute(select(league_ties.c.id).where(league_ties.c.league_id == league_id)
                     .limit(1)).first() is not None

def roster_problems(lg_row, players):
    """What a roster still needs, as short sentences (empty list = fine)."""
    out = []
    n = len(players)
    men = sum(p["gender"] == "M" for p in players)
    women = n - men
    if n < (lg_row["roster_min"] or 0):
        out.append(f"{n} of at least {lg_row['roster_min']} players")
    if men < (lg_row["min_men"] or 0):
        out.append(f"{men} of at least {lg_row['min_men']} men")
    if women < (lg_row["min_women"] or 0):
        out.append(f"{women} of at least {lg_row['min_women']} women")
    return out

def _team_values(name, contact_name, contact_email, contact_phone, need_contact=True):
    """Checked team details, or an error string."""
    name = validate.text(name, 200)
    if not name or not validate.has_letter_or_digit(name):
        return "Please enter the team name."
    if len(name) > 60:
        return "Team names can be at most 60 characters."
    if any(ch in name for ch in "<>{}[]\\|="):
        return "Team names can't use < > { } [ ] \\ | or =."
    contact_name, err = validate.person_name(contact_name)
    if err:
        return "Team contact: " + err[0].lower() + err[1:]
    if need_contact and not contact_name:
        return "Please enter the team contact's name."
    if contact_email or need_contact:
        contact_email, err = validate.email(contact_email)
        if err:
            return err
    if contact_phone or need_contact:
        contact_phone, err = validate.phone(contact_phone)
        if err:
            return err
    return {"name": name, "contact_name": contact_name or None,
            "contact_email": contact_email or None, "contact_phone": contact_phone or None}

def _roster_values(lgr, players):
    """Check a roster: [(name, gender)] with blank rows skipped. Returns (rows, error)."""
    rows, seen = [], set()
    for name, gender in players:
        name, err = validate.person_name(name)
        if err:
            return None, err
        if not name:
            continue
        if gender not in GENDERS:
            return None, f"Pick M or F for {name}."
        if name.casefold() in seen:
            return None, f"{name} is on the roster twice."
        seen.add(name.casefold())
        rows.append((name, gender))
    probs = roster_problems(lgr, [{"gender": g} for _, g in rows])
    if lgr["roster_max"] and len(rows) > lgr["roster_max"]:
        probs.insert(0, f"{len(rows)} players, at most {lgr['roster_max']}")
    if probs:
        return None, "The roster needs fixing: " + "; ".join(probs) + "."
    return rows, None

def _same_name(c, league_id, name, but=None):
    q = select(league_teams.c.id).where(
        league_teams.c.league_id == league_id, league_teams.c.status.in_(["pending", "confirmed"]),
        func.lower(league_teams.c.name) == name.lower())
    if but:
        q = q.where(league_teams.c.id != but)
    return c.execute(q).first() is not None

def _confirmed_count(c, league_id):
    return c.execute(select(func.count()).select_from(league_teams).where(
        league_teams.c.league_id == league_id, league_teams.c.status == "confirmed")).scalar()

def register_league_team(league_id, name, contact_name, contact_email, contact_phone, players,
                         by_admin=False, confirm=False):
    """A team signs up with its roster ([(name, "M"/"F")]); the organizer approves it later.
    One contact (name, email, phone) per team; other players give names only.
    by_admin: the organizer adds it (works while sign-up is closed); confirm: approve at once.
    Returns (ref, None) or (None, error)."""
    vals = _team_values(name, contact_name, contact_email, contact_phone)
    if isinstance(vals, str):
        return None, vals
    if not vals["contact_email"] or not vals["contact_phone"]:
        return None, "Please enter the team contact's email and phone number."
    with engine().begin() as c:
        lgr = _lock_league(c, league_id)
        if not lgr or not (lgr["is_open"] or by_admin):
            return None, "Team sign-up is closed for this league."
        rows, err = _roster_values(lgr, players)
        if err:
            return None, err
        if _same_name(c, league_id, vals["name"]):
            return None, "Another team already uses that name. Please pick another."
        active = c.execute(select(func.count()).select_from(league_teams).where(
            league_teams.c.league_id == league_id,
            league_teams.c.status.in_(["pending", "confirmed"]))).scalar()
        if active >= MAX_LEAGUE_SIGNUPS and not by_admin:
            return None, "This league has all the sign-ups it can take. Please contact the organizer."
        if not by_admin and c.execute(select(league_teams.c.id).where(
                league_teams.c.league_id == league_id, league_teams.c.status == "pending",
                or_(func.lower(league_teams.c.contact_email) == vals["contact_email"].lower(),
                    league_teams.c.contact_phone == vals["contact_phone"]))).first():
            return None, ("This contact already has a team waiting for approval. "
                          "Please contact the organizer to change it.")
        status = "pending"
        if confirm:
            if _has_schedule(c, league_id):
                return None, "The schedule is already made, so no more teams can be approved."
            if _confirmed_count(c, league_id) >= lg.TEAMS:
                return None, f"{lg.TEAMS} teams are already approved."
            status = "confirmed"
        ref = new_ref()
        while c.execute(select(league_teams.c.id).where(league_teams.c.ref == ref)).first() or \
                c.execute(select(registrations.c.id).where(registrations.c.ref == ref)).first():
            ref = new_ref()
        tid = c.execute(insert(league_teams).values(
            league_id=league_id, ref=ref, status=status, created_at=now(), **vals)
        ).inserted_primary_key[0]
        for pname, gender in rows:
            c.execute(insert(league_players).values(team_id=tid, name=pname, gender=gender))
        return ref, None

def get_league_team(team_id):
    with engine().connect() as c:
        return _row(c, league_teams, team_id)

def get_league_team_by_ref(ref):
    """The team with its league and players (for the status page), or None."""
    ref = validate.ref_code(ref)
    if not ref:
        return None
    with engine().connect() as c:
        t = c.execute(select(league_teams).where(league_teams.c.ref == ref)).mappings().first()
        if not t:
            return None
        t = dict(t)
        t["league"] = _row(c, leagues, t["league_id"])
        t["players"] = [dict(p) for p in c.execute(select(league_players).where(
            league_players.c.team_id == t["id"]).order_by(league_players.c.gender,
                                                          league_players.c.name)).mappings()]
        return t

def set_league_team(team_id, name, contact_name=None, contact_email=None, contact_phone=None,
                    paid1=None, paid2=None, note=None):
    """Organizer edits a team's details. Returns an error string or None."""
    vals = _team_values(name, contact_name, contact_email, contact_phone, need_contact=False)
    if isinstance(vals, str):
        return vals
    if paid1 is not None:
        vals["paid1"] = 1 if paid1 else 0
    if paid2 is not None:
        vals["paid2"] = 1 if paid2 else 0
    vals["note"] = validate.text(note, 500, multiline=True) or None
    with engine().begin() as c:
        t = _row(c, league_teams, team_id)
        if not t:
            return "Team not found."
        if _same_name(c, t["league_id"], vals["name"], but=team_id):
            return "Another team already has that name."
        c.execute(update(league_teams).where(league_teams.c.id == team_id).values(**vals))
    return None

def set_league_team_status(team_id, status):
    """Approve (confirmed), reject, withdraw or reopen (pending) a team.
    At most 8 approved teams; once the schedule is made the 8 can't change."""
    if status not in TEAM_STATUSES:
        return "Unknown status."
    with engine().begin() as c:
        t = _row(c, league_teams, team_id)
        if not t:
            return "Team not found."
        _lock_league(c, t["league_id"])
        if t["status"] == status:
            return None
        if _has_schedule(c, t["league_id"]) and "confirmed" in (t["status"], status):
            return "The schedule is already made, so the 8 teams are fixed."
        if status == "confirmed":
            if _confirmed_count(c, t["league_id"]) >= lg.TEAMS:
                return f"{lg.TEAMS} teams are already approved. Move one back first."
            if _same_name(c, t["league_id"], t["name"], but=team_id):
                return "Another team already has that name. Rename this one first."
        c.execute(update(league_teams).where(league_teams.c.id == team_id).values(status=status))
    return None

def delete_league_team(team_id):
    """Delete a team that isn't in the schedule. Returns an error string or None."""
    with engine().begin() as c:
        t = _row(c, league_teams, team_id)
        if not t:
            return "Team not found."
        _lock_league(c, t["league_id"])
        if c.execute(select(league_ties.c.id).where(or_(league_ties.c.team_a == team_id,
                                                        league_ties.c.team_b == team_id))
                     .limit(1)).first():
            return "This team is in the schedule, so it can't be deleted."
        c.execute(delete(league_players).where(league_players.c.team_id == team_id))
        c.execute(delete(league_deductions).where(league_deductions.c.team_id == team_id))
        c.execute(delete(assets).where(assets.c.name == f"{LOGO_PREFIX}:{team_id}"))
        c.execute(delete(league_teams).where(league_teams.c.id == team_id))
    return None

def set_team_numbers(league_id, order):
    """Renumber the approved teams: `order` is team ids, team 1 first. Before the schedule only."""
    with engine().begin() as c:
        if not _lock_league(c, league_id):
            return "League not found."
        if _has_schedule(c, league_id):
            return "The schedule is already made, so team numbers are fixed."
        ids = [r[0] for r in c.execute(select(league_teams.c.id).where(
            league_teams.c.league_id == league_id, league_teams.c.status == "confirmed"))]
        if sorted(order) != sorted(ids):
            return "Give every approved team a number once."
        _number(c, league_id, order)
    return None

def _number(c, league_id, order):
    c.execute(update(league_teams).where(league_teams.c.league_id == league_id).values(num=None))
    for i, tid in enumerate(order, start=1):
        c.execute(update(league_teams).where(league_teams.c.id == tid).values(num=i))

def add_league_player(team_id, name, gender):
    """Organizer adds a player. Returns (player id, None) or (None, error). The roster
    maximum applies."""
    name, err = validate.person_name(name)
    if err or not name:
        return None, err or "Please enter the player's name."
    if gender not in GENDERS:
        return None, "Choose M or F."
    with engine().begin() as c:
        t = _row(c, league_teams, team_id)
        if not t:
            return None, "Team not found."
        lgr = _lock_league(c, t["league_id"])
        names = [r[0] for r in c.execute(select(league_players.c.name)
                                         .where(league_players.c.team_id == team_id))]
        if name.casefold() in {n.casefold() for n in names}:
            return None, "This player is already on the team."
        if lgr["roster_max"] and len(names) >= lgr["roster_max"]:
            return None, f"A roster has at most {lgr['roster_max']} players."
        return c.execute(insert(league_players).values(team_id=team_id, name=name, gender=gender)
                         ).inserted_primary_key[0], None

def delete_league_player(team_id, player_id):
    """Remove a player who hasn't played a game yet (lineups keep who played)."""
    with engine().begin() as c:
        if c.execute(select(league_lineups.c.id).where(league_lineups.c.player_id == player_id)
                     .limit(1)).first():
            return "This player is in a recorded lineup, so they stay on the roster."
        c.execute(delete(league_players).where(league_players.c.id == player_id,
                                               league_players.c.team_id == team_id))
    return None

def league_teams_of(league_id, statuses=("confirmed",)):
    """Teams (approved only by default) in number order, then sign-up order, each with
    `players` (men first, by name), `problems` and `has_logo`."""
    with engine().connect() as c:
        lgr = _row(c, leagues, league_id)
        q = select(league_teams).where(league_teams.c.league_id == league_id)
        if statuses:
            q = q.where(league_teams.c.status.in_(statuses))
        teams = [dict(r) for r in c.execute(q.order_by(
            league_teams.c.num.is_(None), league_teams.c.num, league_teams.c.created_at,
            league_teams.c.id)).mappings()]
        ids = [t["id"] for t in teams]
        players, logos = {}, set()
        if ids:
            for p in c.execute(select(league_players).where(league_players.c.team_id.in_(ids))
                               .order_by(league_players.c.gender.desc(), league_players.c.name)
                               ).mappings():
                players.setdefault(p["team_id"], []).append(dict(p))
            names = [f"{LOGO_PREFIX}:{i}" for i in ids]
            logos = {int(r[0].split(":")[1]) for r in c.execute(
                select(assets.c.name).where(assets.c.name.in_(names)))}
        for t in teams:
            t["players"] = players.get(t["id"], [])
            t["problems"] = roster_problems(lgr, t["players"]) if lgr else []
            t["has_logo"] = t["id"] in logos
        return teams

def save_team_logo(team_id, data):
    save_asset(f"{LOGO_PREFIX}:{team_id}", data)

def get_team_logo(team_id):
    return get_asset(f"{LOGO_PREFIX}:{team_id}")

def delete_team_logo(team_id):
    with engine().begin() as c:
        c.execute(delete(assets).where(assets.c.name == f"{LOGO_PREFIX}:{team_id}"))

# -- schedule and scores

def _tie_dict(r):
    t = dict(r)
    t["a"], t["b"] = t["team_a"], t["team_b"]
    t["games"] = [None if t[f"{g.lower()}_a"] is None else (t[f"{g.lower()}_a"], t[f"{g.lower()}_b"])
                  for g in lg.GAMES]
    t["summary"] = lg.tie_summary(t["games"])
    t["winner"] = lg.tie_winner(t)
    return t

def _ties(c, league_id):
    return [_tie_dict(r) for r in c.execute(select(league_ties).where(
        league_ties.c.league_id == league_id).order_by(
        league_ties.c.week, league_ties.c.round, league_ties.c.court)).mappings()]

def make_league_schedule(league_id, shuffle=False):
    """Weeks 1-7 from the 8 teams (by team number; `shuffle` draws the numbers first).
    Returns an error string or None."""
    with engine().begin() as c:
        if not _lock_league(c, league_id):
            return "League not found."
        if _has_schedule(c, league_id):
            return "This league already has a schedule."
        teams = [r[0] for r in c.execute(select(league_teams.c.id).where(
            league_teams.c.league_id == league_id, league_teams.c.status == "confirmed")
            .order_by(league_teams.c.num.is_(None), league_teams.c.num,
                      league_teams.c.created_at, league_teams.c.id))]
        if len(teams) != lg.TEAMS:
            return f"The schedule needs {lg.TEAMS} approved teams; this league has {len(teams)}."
        if shuffle:
            random.SystemRandom().shuffle(teams)
        _number(c, league_id, teams)
        for t in lg.regular_schedule():
            c.execute(insert(league_ties).values(
                league_id=league_id, week=t["week"], round=t["round"], court=t["court"],
                stage="regular", team_a=teams[t["a"] - 1], team_b=teams[t["b"] - 1]))
    return None

def delete_league_schedule(league_id):
    """Remove the whole schedule, playoffs included. Refused once any score is in."""
    with engine().begin() as c:
        _lock_league(c, league_id)
        if any(t["summary"]["played"] for t in _ties(c, league_id)):
            return "Scores are already in. Clear them first to remake the schedule."
        c.execute(delete(league_lineups).where(league_lineups.c.tie_id.in_(
            select(league_ties.c.id).where(league_ties.c.league_id == league_id))))
        c.execute(delete(league_ties).where(league_ties.c.league_id == league_id))
        c.execute(update(league_teams).where(league_teams.c.league_id == league_id).values(num=None))
    return None

def _deductions(c, league_id):
    return [dict(r) for r in c.execute(select(league_deductions).where(
        league_deductions.c.league_id == league_id).order_by(
        league_deductions.c.week, league_deductions.c.id)).mappings()]

def _standings(c, lgr, teams, ties):
    ded = {}
    for d in _deductions(c, lgr["id"]):
        ded[d["team_id"]] = ded.get(d["team_id"], 0) + d["points"]
    deciders = [int(x) for x in (lgr.get("deciders") or "").split(",") if x.strip().isdigit()]
    return lg.standings([t["id"] for t in teams], ties, ded, deciders)

def league_overview(league_id):
    """Everything the league pages need: league, teams (by id), ties, standings, deductions,
    weeks (week -> round -> ties), progress counts and final places."""
    with engine().connect() as c:
        lgr = _row(c, leagues, league_id)
        if not lgr:
            return None
    teams = league_teams_of(league_id)
    with engine().connect() as c:
        ties = _ties(c, league_id)
        rows = _standings(c, lgr, teams, ties)
        deductions = _deductions(c, league_id)
    weeks = {}
    for t in ties:
        weeks.setdefault(t["week"], {}).setdefault(t["round"], []).append(t)
    regular = [t for t in ties if t["stage"] == "regular"]
    r2 = [t for t in ties if t["week"] == lg.PLAYOFF_WEEK and t["round"] == 2]
    return {"league": lgr, "teams": {t["id"]: t for t in teams}, "team_list": teams,
            "ties": ties, "weeks": weeks, "standings": rows, "deductions": deductions,
            "needs_decider": lg.needs_decider(rows),
            "regular_done": sum(t["summary"]["complete"] for t in regular),
            "regular_total": len(regular),
            "has_playoffs": any(t["stage"] != "regular" for t in ties),
            "places": lg.final_places(r2) if len(r2) == 4 else {}}

def _refill_playoffs(c, league_id):
    """Fill playoff round 2 teams from round 1 results."""
    ties = _ties(c, league_id)
    r1 = [t for t in ties if t["week"] == lg.PLAYOFF_WEEK and t["round"] == 1]
    r2 = [t for t in ties if t["week"] == lg.PLAYOFF_WEEK and t["round"] == 2]
    if len(r1) != 4 or len(r2) != 4:
        return
    for want, have in zip(lg.playoff_round2(r1), r2):
        if (want["a"], want["b"]) != (have["team_a"], have["team_b"]):
            c.execute(update(league_ties).where(league_ties.c.id == have["id"])
                      .values(team_a=want["a"], team_b=want["b"]))

def make_playoffs(league_id):
    """Week 8 from the standings once every regular-season tie is complete.
    Returns an error string or None."""
    with engine().begin() as c:
        lgr = _lock_league(c, league_id)
        if not lgr:
            return "League not found."
        ties = _ties(c, league_id)
        regular = [t for t in ties if t["stage"] == "regular"]
        if not regular:
            return "Make the schedule first."
        if any(t["stage"] != "regular" for t in ties):
            return "The playoffs are already set."
        left = sum(not t["summary"]["complete"] for t in regular)
        if left:
            return f"{left} regular-season ties still need all four scores."
        teams = [dict(r) for r in c.execute(select(league_teams).where(
            league_teams.c.league_id == league_id, league_teams.c.status == "confirmed")
            .order_by(league_teams.c.num)).mappings()]
        rows = _standings(c, lgr, teams, ties)
        if lg.needs_decider(rows):
            return "Some teams are level on every tiebreaker. Record the deciding game first."
        r1 = lg.playoff_round1([r["team"] for r in rows])
        for t in r1 + lg.playoff_round2(r1):
            c.execute(insert(league_ties).values(
                league_id=league_id, week=t["week"], round=t["round"], court=t["court"],
                stage=t["stage"], team_a=t["a"], team_b=t["b"]))
    return None

def delete_playoffs(league_id):
    with engine().begin() as c:
        _lock_league(c, league_id)
        po = [t for t in _ties(c, league_id) if t["stage"] != "regular"]
        if any(t["summary"]["played"] for t in po):
            return "Playoff scores are already in. Clear them first."
        c.execute(delete(league_lineups).where(league_lineups.c.tie_id.in_([t["id"] for t in po])))
        c.execute(delete(league_ties).where(league_ties.c.league_id == league_id,
                                            league_ties.c.stage != "regular"))
    return None

def set_league_deciders(league_id, order):
    """Record deciding games: team ids, the winner first. Only teams of this league."""
    with engine().begin() as c:
        if not _lock_league(c, league_id):
            return "League not found."
        ids = {r[0] for r in c.execute(select(league_teams.c.id)
                                       .where(league_teams.c.league_id == league_id))}
        if len(set(order)) != len(order) or set(order) - ids:
            return "Pick teams of this league, once each."
        c.execute(update(leagues).where(leagues.c.id == league_id)
                  .values(deciders=",".join(map(str, order)) or None))
    return None

def _check_lineups(c, t, lineups):
    """Check a lineup {game: {"a": [player ids], "b": [...]}} against the two rosters.
    Returns (rows to insert, None) or (None, error)."""
    rows = []
    if not lineups:
        return rows, None
    roster = {}
    for side in ("a", "b"):
        team = t["team_" + side]
        roster[side] = {p["id"]: p for p in c.execute(select(league_players).where(
            league_players.c.team_id == team)).mappings()}
    mixed = {"a": set(), "b": set()}
    for kind in lg.GAMES:
        for side in ("a", "b"):
            ids = [i for i in (lineups.get(kind) or {}).get(side) or [] if i]
            if not ids:
                continue
            if len(ids) == 1:
                return None, f"{lg.GAME_NAMES[kind]}: pick both players, or leave both empty."
            name = lg.GAME_NAMES[kind]
            if len(ids) != 2 or ids[0] == ids[1]:
                return None, f"{name}: pick two different players for each team."
            ps = [roster[side].get(i) for i in ids]
            if None in ps:
                return None, f"{name}: pick players from the team's roster."
            genders = sorted(p["gender"] for p in ps)
            need = {"WD": ["F", "F"], "MD": ["M", "M"]}.get(kind, ["F", "M"])
            if genders != need:
                return None, f"{name}: needs " + {"WD": "two women", "MD": "two men"}.get(
                    kind, "one man and one woman") + "."
            if kind in ("XA", "XB"):
                again = [p["name"] for p in ps if p["id"] in mixed[side]]
                if again:
                    return None, f"{again[0]} can play only one mixed doubles game per tie."
                mixed[side].update(ids)
            rows += [{"tie_id": t["id"], "game": kind, "team_id": t["team_" + side],
                      "player_id": i} for i in ids]
    return rows, None

def tie_lineups(league_id):
    """{tie id: {game: {team id: [player names]}}} for the league's recorded lineups."""
    out = {}
    with engine().connect() as c:
        q = (select(league_lineups.c.tie_id, league_lineups.c.game, league_lineups.c.team_id,
                    league_lineups.c.player_id, league_players.c.name)
             .join(league_ties, league_ties.c.id == league_lineups.c.tie_id)
             .join(league_players, league_players.c.id == league_lineups.c.player_id)
             .where(league_ties.c.league_id == league_id).order_by(league_lineups.c.id))
        for r in c.execute(q).mappings():
            out.setdefault(r["tie_id"], {}).setdefault(r["game"], {}).setdefault(
                r["team_id"], []).append({"id": r["player_id"], "name": r["name"]})
    return out

def record_tie(league_id, tie_id, games, decider=None, lineups=None):
    """Save a tie's scores. `games`: four (a, b) pairs or None (not played), in league.GAMES
    order. `decider`: the team that won a deciding game, for a playoff tie level after four
    games. `lineups` (optional): {game: {"a": [2 player ids], "b": [...]}}; given, it replaces
    the tie's recorded lineup. Returns an error string or None."""
    games = list(games)
    if len(games) != len(lg.GAMES):
        return "A tie has four games."
    for kind, g in zip(lg.GAMES, games):
        if g is None:
            continue
        err = lg.check_game(*g)
        if err:
            return f"{lg.GAME_NAMES[kind]}: {err}"
    with engine().begin() as c:
        _lock_league(c, league_id)
        ties = _ties(c, league_id)
        t = next((x for x in ties if x["id"] == tie_id), None)
        if not t:
            return "Tie not found."
        if t["team_a"] is None or t["team_b"] is None:
            return "Both teams of this tie aren't known yet."
        if t["stage"] == "regular" and any(x["stage"] != "regular" for x in ties):
            return "The playoffs are set from these results. Remove the playoffs to change them."
        new = dict(t, games=games, decider=decider)
        if decider is not None:
            if t["stage"] == "regular":
                return "Regular-season ties have no deciding game."
            if decider not in (t["team_a"], t["team_b"]):
                return "Pick one of the two teams."
            s = lg.tie_summary(games)
            if not s["complete"] or s["winner"]:
                new["decider"] = None  # only kept while the four games are level
        if t["week"] == lg.PLAYOFF_WEEK and t["round"] == 1 \
                and (lg.tie_winner(new), lg.tie_loser(new)) != (t["winner"], lg.tie_loser(t)):
            fed = [x for x in ties if x["week"] == lg.PLAYOFF_WEEK and x["round"] == 2
                   and x["summary"]["played"] and {x["team_a"], x["team_b"]} & {t["team_a"], t["team_b"]}]
            if fed:
                return "A round 2 tie fed by this one already has scores. Clear that one first."
        rows, err = _check_lineups(c, t, lineups)
        if err:
            return err
        vals = {"decider": new["decider"]}
        for kind, g in zip(lg.GAMES, games):
            vals[f"{kind.lower()}_a"], vals[f"{kind.lower()}_b"] = g if g else (None, None)
        c.execute(update(league_ties).where(league_ties.c.id == tie_id).values(**vals))
        if lineups is not None:
            c.execute(delete(league_lineups).where(league_lineups.c.tie_id == tie_id))
            for r in rows:
                c.execute(insert(league_lineups).values(**r))
        _refill_playoffs(c, league_id)
    return None

def add_league_deduction(league_id, team_id, week, points=1, note=None):
    note = validate.text(note, 200) or None
    if not isinstance(week, int) or not 1 <= week <= lg.PLAYOFF_WEEK:
        return "Pick a week."
    if not isinstance(points, int) or not 1 <= points <= 10:
        return "Points must be 1 to 10."
    with engine().begin() as c:
        t = _row(c, league_teams, team_id)
        if not t or t["league_id"] != league_id:
            return "Team not found."
        c.execute(insert(league_deductions).values(league_id=league_id, team_id=team_id,
                                                   week=week, points=points, note=note))
    return None

def delete_league_deduction(league_id, deduction_id):
    with engine().begin() as c:
        c.execute(delete(league_deductions).where(league_deductions.c.id == deduction_id,
                                                  league_deductions.c.league_id == league_id))
