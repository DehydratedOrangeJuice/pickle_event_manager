"""Reading and checking what the forms send. Each checker returns (values, None) or (None, message)."""
import re
from datetime import date

from flask import flash, request

import brackets as bk
import league as lg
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


def read_image_upload(field="qr"):
    """The uploaded file's bytes if it is a real PNG/JPEG/GIF/WebP under 2 MB, else None."""
    f = request.files.get(field)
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


def league_form(f):
    """Validate the league settings form. Returns (values, None) or (None, error message)."""
    vals = {
        "name": clean(f.get("name")),
        "start_date": clean(f.get("start_date"), 10) or None,
        "venue": clean(f.get("venue")) or None,
        "checkin_time": clean(f.get("checkin_time"), 20) or None,
        "round1_time": clean(f.get("round1_time"), 20) or None,
        "round2_time": clean(f.get("round2_time"), 20) or None,
        "roster_min": to_int(f.get("roster_min"), None, 1, MAX_ROSTER),
        "roster_max": to_int(f.get("roster_max"), None, 1, MAX_ROSTER),
        "min_men": to_int(f.get("min_men"), None, 0, MAX_ROSTER),
        "min_women": to_int(f.get("min_women"), None, 0, MAX_ROSTER),
        "fee": to_int(f.get("fee") or 0, None, 0, 10_000_000),
        "fee_note": clean(f.get("fee_note"), 300, multiline=True) or None,
        "prizes": clean(f.get("prizes"), 500, multiline=True) or None,
        "organizer": clean(f.get("organizer")) or None,
        "organizer_contact": contacts.join(clean(v, 1200, multiline=True)
                                           for v in (f.getlist("organizer_contact")
                                                     if hasattr(f, "getlist")
                                                     else [f.get("organizer_contact", "")])) or None,
        "is_public": 1 if f.get("is_public") else 0,
        "is_open": 1 if f.get("is_open") else 0,
    }
    if not validate.has_letter_or_digit(vals["name"]):
        return None, "Give the league a name."
    if vals["start_date"]:
        try:
            d = date.fromisoformat(vals["start_date"])
        except ValueError:
            d = None
        if not d or not DATE_RE.match(vals["start_date"]) or not 2000 <= d.year <= 2100:
            return None, "Pick the week 1 date from the calendar."
        vals["start_date"] = d.isoformat()
    for key, label in (("checkin_time", "Check-in"), ("round1_time", "Round 1"), ("round2_time", "Round 2")):
        if vals[key] and not TIME_RE.match(vals[key]):
            return None, f"{label} time: write it like 6:30 PM."
    if None in (vals["roster_min"], vals["roster_max"], vals["min_men"], vals["min_women"]):
        return None, f"Roster sizes are whole numbers from 1 to {MAX_ROSTER} (0 is fine for men and women)."
    if vals["roster_min"] > vals["roster_max"]:
        return None, "The roster minimum can't be above the maximum."
    if vals["min_men"] + vals["min_women"] > vals["roster_max"]:
        return None, "The minimum men and women don't fit in the roster maximum."
    if vals["fee"] is None:
        return None, "The fee is a whole number of pesos (0 is fine)."
    return vals, None


def league_tie(f):
    """The four game scores from a tie card: fields <game>_a and <game>_b (e.g. wd_a, wd_b).
    Blank games are not played yet. Returns (games, None) or (None, error message);
    league.check_game (via db.record_tie) checks the scores themselves."""
    games = []
    for kind in lg.GAMES:
        a, b = (clean(f.get(f"{kind.lower()}_{s}"), 12) for s in ("a", "b"))
        if not a and not b:
            games.append(None)
            continue
        name = lg.GAME_NAMES[kind]
        if not a or not b:
            return None, f"{name}: fill in both scores, or leave both empty."
        pa, pb = to_int(a, None, 0, lg.CAP), to_int(b, None, 0, lg.CAP)
        if pa is None or pb is None or not (a.isascii() and a.isdigit() and b.isascii() and b.isdigit()):
            return None, f"{name}: scores are whole numbers from 0 to {lg.CAP}."
        games.append((pa, pb))
    return games, None


def roster_rows(lgr):
    """How many player rows the sign-up forms show (and read): the league's roster maximum."""
    return max(1, min(MAX_ROSTER, (lgr or {}).get("roster_max") or ROSTER_ROWS))


def league_roster(f, rows=None):
    """The roster rows of the team sign-up form: player_name_<n> and player_gender_<n>.
    Returns [(name, gender)]; db.register_league_team checks names, genders and counts.
    Rows past `rows` are ignored, so pass roster_rows(league) to read every row shown."""
    rows = rows or ROSTER_ROWS
    return [(f.get(f"player_name_{i}", ""), f.get(f"player_gender_{i}", ""))
            for i in range(1, rows + 1)]


ROSTER_ROWS = 10   # default rows on the sign-up form
MAX_ROSTER = db.MAX_ROSTER
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")   # what <input type="date"> sends
# A shown-only game time: 6:30 PM, 6:30pm, 18:30, 7 PM.
TIME_RE = re.compile(r"^(?:[01]?\d|2[0-3])(?::[0-5]\d)?\s?(?:[AaPp]\.?\s?[Mm]\.?)?$")


def league_lineup(f):
    """Lineup selects from a tie card: lu_<game>_<side>_<1|2> hold player ids.
    Returns {game: {"a": [ids], "b": [ids]}}; db.record_tie checks them."""
    out = {}
    for kind in lg.GAMES:
        out[kind] = {side: [i for i in (to_int(f.get(f"lu_{kind.lower()}_{side}_{n}"), 0, 0, validate.MAX_ID)
                                        for n in (1, 2)) if i]
                     for side in ("a", "b")}
    return out
