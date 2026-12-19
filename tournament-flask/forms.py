"""Reading and checking what the forms send. Each checker returns (values, None) or (None, message)."""
from flask import flash, request

import contacts
import db
import security as sec


def to_int(value, default=None, lo=None, hi=None):
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None and n < lo:
        return default
    if hi is not None and n > hi:
        return default
    return n


def clean(value, limit=200):
    return (value or "").strip()[:limit]


def event_form(f):
    """Validate the event form. Returns (values, None) or (None, error message)."""
    vals = {
        "name": clean(f.get("name")),
        "event_date": clean(f.get("event_date"), 50),
        "venue": clean(f.get("venue")),
        "hold_hours": to_int(f.get("hold_hours"), db.DEFAULT_HOLD_HOURS, 1, 720),
        "organizer": clean(f.get("organizer")),
        "organizer_contact": contacts.join(f.getlist("organizer_contact")) if hasattr(f, "getlist")
                             else contacts.join([f.get("organizer_contact", "")]),
        "payment_mode": f.get("payment_mode", ""),
        "payment_note": clean(f.get("payment_note"), 500) or None,
    }
    if not vals["name"]:
        return None, "Give the event a name."
    if not vals["organizer"] or not vals["organizer_contact"]:
        return None, "Add the organizer's name and how teams can contact them."
    if vals["payment_mode"] not in db.PAYMENT_MODES:
        return None, "Choose how teams pay: bank transfer or in person."
    if vals["payment_mode"] == "bank_transfer" and not vals["payment_note"]:
        return None, "For bank transfer, add the account name and number teams should pay to."
    return vals, None


def division_form(f, with_format):
    """Validate the division form. The format can't change once a division exists.
    Returns (values, None) or (None, error message)."""
    vals = {"name": clean(f.get("name")),
            "cap": to_int(f.get("cap"), None, 1, 1000),
            "fee": to_int(f.get("fee"), None, 0, 1_000_000)}
    if with_format:
        vals["format"] = f.get("format") if f.get("format") in ("singles", "doubles") else None
    if not vals["name"] or vals["cap"] is None or vals["fee"] is None or (with_format and not vals["format"]):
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
