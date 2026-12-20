"""Reading and checking what the forms send. Each checker returns (values, None) or (None, message)."""
from flask import flash, request

import brackets as bk
import contacts
import db
import security as sec
import validate
from validate import to_int


def clean(value, limit=200, multiline=False):
    """Form text without control/invisible characters or extra spaces, cut to `limit`."""
    return validate.text(value, limit, multiline)


def event_form(f):
    """Validate the event form. Returns (values, None) or (None, error message)."""
    raw_contacts = f.getlist("organizer_contact") if hasattr(f, "getlist") else [f.get("organizer_contact", "")]
    vals = {
        "name": clean(f.get("name")),
        "event_date": clean(f.get("event_date"), 50),
        "venue": clean(f.get("venue")),
        "hold_hours": to_int(f.get("hold_hours"), None, 1, 720),
        "organizer": clean(f.get("organizer")),
        "organizer_contact": contacts.join(clean(v, contacts.MAX_LEN, multiline=True) for v in raw_contacts),
        "payment_mode": f.get("payment_mode", ""),
        "payment_note": clean(f.get("payment_note"), 500, multiline=True) or None,
    }
    if not validate.has_letter_or_digit(vals["name"]):
        return None, "Give the event a name."
    if vals["hold_hours"] is None:
        return None, "Choose how long a pending entry holds its slot (1 to 720 hours)."
    if not validate.has_letter_or_digit(vals["organizer"]) or not vals["organizer_contact"]:
        return None, "Add the organizer's name and how teams can contact them."
    if vals["payment_mode"] not in db.PAYMENT_MODES:
        return None, "Choose how teams pay: bank transfer or in person."
    if vals["payment_mode"] == "bank_transfer" and not validate.has_letter_or_digit(vals["payment_note"]):
        return None, "For bank transfer, add the account name and number teams should pay to."
    return vals, None


def division_form(f, with_format):
    """Validate the division form. The format can't change once a division exists.
    Returns (values, None) or (None, error message)."""
    vals = {"name": clean(f.get("name")),
            "cap": to_int(f.get("cap"), None, 1, 1000),
            "fee": to_int(f.get("fee"), None, 0, 1_000_000)}
    if with_format:
        vals["format"] = f.get("format") if f.get("format") in db.DIVISION_FORMATS else None
    if not validate.has_letter_or_digit(vals["name"]) or vals["cap"] is None or vals["fee"] is None or (with_format and not vals["format"]):
        return None, "Division needs a name, " + ("a format, " if with_format else "") + \
            "a cap of 1 or more and a fee (0 is fine)."
    return vals, None


def has_upload():
    f = request.files.get("qr")
    return bool(f and f.filename)


def read_image_upload():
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


def match_score(f):
    """The game scores from a match card: fields g<game>_1 and g<game>_2 (team1, team2 points).
    Blank games are skipped. Returns (games as [(p1, p2)], None) or (None, error message).
    Range and level-game checks happen in brackets.parse_score (via db.record_result)."""
    games = []
    for g in range(1, bk.MAX_GAMES + 1):
        a, b = (clean(f.get(f"g{g}_{i}"), 12) for i in (1, 2))
        if not a and not b:
            continue
        if not a or not b:
            return None, f"Fill in both scores for game {g}, or leave both empty."
        if not (a.isascii() and a.isdigit() and b.isascii() and b.isdigit()):
            return None, f"Game {g}: scores are whole numbers from 0 to {bk.MAX_POINTS}."
        pa, pb = to_int(a, None, 0, bk.MAX_POINTS), to_int(b, None, 0, bk.MAX_POINTS)
        if pa is None or pb is None:
            return None, f"Game {g}: scores are whole numbers from 0 to {bk.MAX_POINTS}."
        games.append((pa, pb))
    return games, None
