"""Data layer. SQLite locally; set DATABASE_URL (e.g. Supabase Postgres) in production."""
import os, secrets
from datetime import datetime, timedelta, timezone
from sqlalchemy import (create_engine, MetaData, Table, Column, Integer, String, Text,
                        DateTime, LargeBinary, ForeignKey, select, update, insert, delete, func, or_)

DEFAULT_HOLD_HOURS = 24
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
    Column("organizer_contact", String(200)),   # how teams reach them: phone, email or page link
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
    Column("contact_email", String(200)), Column("contact_phone", String(50)),  # one team contact
    Column("status", String(20), default="pending"),  # pending|confirmed|rejected|expired|cancelled
    Column("created_at", DateTime), Column("hold_until", DateTime),
    Column("admin_note", Text))
assets = Table("assets", meta,
    Column("name", String(50), primary_key=True), Column("data", LargeBinary))

_engine = None
def engine():
    global _engine
    if _engine is None:
        url = secret("DATABASE_URL", "sqlite:///pikol.db")
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql://", 1)
        _engine = create_engine(url, pool_pre_ping=True)
        meta.create_all(_engine)
    return _engine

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
    with engine().begin() as c:
        c.execute(insert(divisions).values(event_id=event_id, name=name, format=fmt, cap=cap, fee=fee))

def set_division(div_id, **vals):
    with engine().begin() as c:
        c.execute(update(divisions).where(divisions.c.id == div_id).values(**vals))

def list_events(open_only=False):
    q = select(events).order_by(events.c.id.desc())
    if open_only:
        q = q.where(events.c.is_open == 1)
    with engine().connect() as c:
        return [dict(r) for r in c.execute(q).mappings()]

def list_divisions(event_id):
    with engine().begin() as c:
        _expire(c)
        rows = [dict(r) for r in c.execute(
            select(divisions).where(divisions.c.event_id == event_id).order_by(divisions.c.id)).mappings()]
        for r in rows:
            r["taken"] = _taken(c, r["id"])
            r["left"] = max(r["cap"] - r["taken"], 0)
        return rows

# ---- registrations ----
def _check_cap(c, division_id, msg):
    dv = _row(c, divisions, division_id)
    if _taken(c, division_id) >= dv["cap"]:
        return msg
    return None

def register(event_id, division_id, p1_name, contact_email, contact_phone, p2_name=None):
    """One team contact (email + phone) per registration; other players give names only.
    Returns (ref, None) on success or (None, error message)."""
    p1_name = (p1_name or "").strip()
    p2_name = (p2_name or "").strip() or None
    contact_email = (contact_email or "").strip()
    contact_phone = (contact_phone or "").strip()
    if not p1_name:
        return None, "Please enter the player's name."
    if not contact_email or "@" not in contact_email:
        return None, "Please enter a valid contact email."
    if not contact_phone:
        return None, "Please enter a contact phone number."
    with engine().begin() as c:
        _expire(c)
        ev = _row(c, events, event_id)
        dv = _row(c, divisions, division_id)
        if not ev or not dv or not ev["is_open"]:
            return None, "Registration is closed for this event."
        if dv["event_id"] != ev["id"]:
            return None, "That division is not part of this event."
        if dv["format"] == "doubles" and not p2_name:
            return None, "Doubles needs a partner's name."
        if dv["format"] == "singles":
            p2_name = None
        if _taken(c, division_id) >= dv["cap"]:
            return None, "Sorry, this division just filled up."
        same_contact = c.execute(select(func.count()).select_from(registrations).where(
            registrations.c.event_id == event_id, registrations.c.status == "pending",
            or_(func.lower(registrations.c.contact_email) == contact_email.lower(),
                registrations.c.contact_phone == contact_phone))).scalar()
        if same_contact >= MAX_PENDING_PER_CONTACT:
            return None, ("This contact already has several unpaid entries for this event. "
                          "Please pay for those first, or contact the organizer.")
        ref = new_ref()
        c.execute(insert(registrations).values(
            ref=ref, event_id=event_id, division_id=division_id,
            p1_name=p1_name, p2_name=p2_name,
            contact_email=contact_email, contact_phone=contact_phone,
            status="pending", created_at=now(),
            hold_until=now() + timedelta(hours=ev["hold_hours"] or DEFAULT_HOLD_HOURS)))
        return ref, None

def get_by_ref(ref):
    ref = (ref or "").strip().upper()
    if not ref or len(ref) > 20:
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
        if note is not None:
            vals["admin_note"] = note
        c.execute(update(registrations).where(registrations.c.id == reg_id).values(**vals))
    return None

def extend_hold(reg_id, hours):
    """Give a pending entry more time, or revive an expired/rejected/cancelled one as pending.
    Reviving re-checks the cap. Confirmed entries are left alone. Returns an error string or None."""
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
