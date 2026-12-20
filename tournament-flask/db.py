"""Data layer. SQLite locally; set DATABASE_URL (e.g. Supabase Postgres) in production."""
import os
import random
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import (create_engine, MetaData, Table, Column, Index, Integer, String, Text,
                        DateTime, LargeBinary, ForeignKey, select, update, insert, delete, func, or_,
                        inspect, text)

import brackets as bk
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
