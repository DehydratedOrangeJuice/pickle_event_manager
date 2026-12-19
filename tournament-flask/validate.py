"""Checks for what people type into the forms. Pure Python, no Flask or database code,
so both forms.py and db.py can use it.

Every text value goes through `text()` first: it drops control characters (a NUL byte
makes Postgres refuse the whole insert), invisible formatting characters such as
zero-width spaces, and extra spaces, then cuts it to a length limit.
"""
import re
import unicodedata

MAX_ID = 2**31 - 1          # largest id a Postgres INTEGER column can hold
NAME_MAX = 100              # player names
EMAIL_MAX = 254             # the longest valid email address
PHONE_MIN_DIGITS, PHONE_MAX_DIGITS = 7, 15   # 15 is the international (E.164) maximum

_EMAIL = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")
_PHONE_CHARS = re.compile(r"^\+?[\d\s().-]+$")
_NAME_BANNED = "<>{}[]\\|@="
_REF = re.compile(r"^PK-[A-Z0-9]{4,16}$")


def text(value, limit=200, multiline=False):
    """Trimmed text without control or invisible characters, at most `limit` long.
    One-line fields also collapse runs of spaces; multi-line fields keep line breaks."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFC", str(value))
    keep = []
    for ch in s:
        if ch == "\n" and multiline:
            keep.append(ch)
        elif ch in "\t\r\n" or unicodedata.category(ch) == "Zs":
            keep.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue  # NUL and other control codes, zero-width and direction marks, unassigned
        else:
            keep.append(ch)
    s = "".join(keep)
    if multiline:
        lines = [re.sub(r" {2,}", " ", ln).strip() for ln in s.split("\n")]
        s = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    else:
        s = re.sub(r" {2,}", " ", s)
    return s.strip()[:limit].strip()


def has_letter_or_digit(s):
    return any(ch.isalnum() for ch in s or "")


def person_name(value):
    """(clean name, None) or (None, error). A name needs at least one letter."""
    s = text(value, NAME_MAX + 1)
    if not s:
        return None, None
    if len(s) > NAME_MAX:
        return None, f"Names can be at most {NAME_MAX} characters."
    if not any(ch.isalpha() for ch in s):
        return None, "Names need at least one letter."
    if any(ch in s for ch in _NAME_BANNED):
        return None, "Names can't contain " + " ".join(_NAME_BANNED) + "."
    return s, None


def email(value):
    """(clean email, None) or (None, error)."""
    s = text(value, EMAIL_MAX + 1)
    if not s or len(s) > EMAIL_MAX or not _EMAIL.match(s) or ".." in s:
        return None, "Please enter a valid contact email, like name@example.com."
    local, domain = s.rsplit("@", 1)
    if len(local) > 64:
        return None, "Please enter a valid contact email, like name@example.com."
    return local + "@" + domain.lower(), None


def phone(value):
    """(normalised phone, None) or (None, error). Spaces, dashes, dots and brackets are
    dropped so the same number always looks the same (this keeps the per-contact limit
    from being dodged with different spacing). A Philippine +63 number is stored in its
    local 0 form: "+63 917 123 4567" becomes "09171234567"."""
    s = text(value, 40)
    bad = ("Please enter a valid contact phone number, like 0917 123 4567. "
           "Use digits only (spaces, dashes and a leading + are fine).")
    if not s or not _PHONE_CHARS.match(s):
        return None, bad
    digits = re.sub(r"\D", "", s)
    if not PHONE_MIN_DIGITS <= len(digits) <= PHONE_MAX_DIGITS:
        return None, bad
    if s.startswith("+"):
        if digits.startswith("63") and len(digits) == 12:
            return "0" + digits[2:], None
        return "+" + digits, None
    return digits, None


def pretty_phone(p):
    """A stored phone for people to read: "09171234567" -> "0917 123 4567". Others as stored."""
    p = p or ""
    if len(p) == 11 and p.startswith("09") and p.isdigit():
        return f"{p[:4]} {p[4:7]} {p[7:]}"
    return p


def ref_code(value):
    """A reference code as typed ("pk-abcd2345", "ABCD2345") -> "PK-ABCD2345", or None."""
    s = re.sub(r"\s", "", text(value, 30)).upper()
    if s.startswith("PK-"):
        body = s[3:]
    elif s.startswith("PK") and len(s) == 10:  # "PKABCD2345": the hyphen was left out
        body = s[2:]
    else:
        body = s
    s = "PK-" + body
    return s if _REF.match(s) else None


def to_int(value, default=None, lo=None, hi=None):
    """An int from form text, or `default` when it is blank, not a whole number or out of range.
    Never returns anything bigger than a database id can hold."""
    try:
        s = str(value).strip()
        if len(s) > 12:
            return default
        n = int(s)
    except (TypeError, ValueError):
        return default
    if abs(n) > MAX_ID:
        return default
    if lo is not None and n < lo:
        return default
    if hi is not None and n > hi:
        return default
    return n
