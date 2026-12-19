"""Turns an event's free-text date into the calendar block shown on event cards."""
from datetime import datetime

_DATE_FORMATS = ("%b %d, %Y", "%b %d %Y", "%B %d, %Y", "%B %d %Y", "%Y-%m-%d", "%m/%d/%Y", "%d %b %Y", "%d %B %Y")
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def date_block(text):
    """Split an event's free-text date into the big calendar block on event cards.
    Returns {top, big, bottom} (e.g. JAN / 25 / Sat), or None when the text isn't a date."""
    text = (text or "").strip()
    head = text.split("·")[0].strip()
    for n in range(len(head), 5, -1):  # allow a trailing time: "Jan 25, 2027, 8 AM"
        part = head[:n].strip(" ,")
        for fmt in _DATE_FORMATS:
            try:
                d = datetime.strptime(part, fmt)
            except ValueError:
                continue
            return {"top": d.strftime("%b").upper(), "big": str(d.day), "bottom": d.strftime("%a")}
    words = text.lower().replace(",", " ").split()
    if len(words) >= 2 and words[0] == "every" and words[1].rstrip("s") in _WEEKDAYS:
        return {"top": "EVERY", "big": words[1][:3].upper(), "bottom": "weekly"}
    return None
