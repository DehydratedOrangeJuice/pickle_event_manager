"""Organizer contacts: one per line in events.organizer_contact.

Each line is a phone number, an email, a social media page or another link.
`parse` turns them into buttons; social links get the platform's own look.
No database code here.
"""
import re
from urllib.parse import urlparse

MAX_CONTACTS = 6
MAX_LEN = 200

# (kind, label, host suffixes). Order matters: Messenger before Facebook.
PLATFORMS = (
    ("messenger", "Messenger", ("m.me", "messenger.com")),
    ("facebook", "Facebook", ("facebook.com", "fb.com", "fb.me")),
    ("instagram", "Instagram", ("instagram.com", "instagr.am")),
    ("tiktok", "TikTok", ("tiktok.com",)),
    ("whatsapp", "WhatsApp", ("wa.me", "whatsapp.com")),
    ("viber", "Viber", ("viber.com", "vb.me")),
    ("x", "X", ("x.com", "twitter.com")),
    ("youtube", "YouTube", ("youtube.com", "youtu.be")),
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+?[\d\s().-]{7,20}$")
_DOMAIN = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}(/.*)?$", re.I)


def split(text):
    """The contact lines, trimmed, without blanks or repeats."""
    seen, out = set(), []
    for line in (text or "").replace("·", "\n").splitlines():
        line = line.strip()[:MAX_LEN]
        if line and line.lower() not in seen:
            seen.add(line.lower())
            out.append(line)
    return out


def join(values):
    """Form values (several inputs) -> stored text, one contact per line."""
    return "\n".join(split("\n".join(values))[:MAX_CONTACTS])


def _link(text):
    """An https URL for text that looks like a web link, else None. Only http(s) links pass."""
    t = text.strip()
    if t.lower().startswith(("http://", "https://")):
        url = t
    elif _DOMAIN.match(t) and " " not in t:
        url = "https://" + t
    else:
        return None
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    return url


def _handle(url):
    """A short label from a profile link: facebook.com/pikolclub -> pikolclub."""
    path = urlparse(url).path.strip("/").split("/")
    name = path[0] if path and path[0] else ""
    return name.lstrip("@")[:40]


def parse(text):
    """[{kind, label, href, text}] for each contact line."""
    out = []
    for line in split(text):
        if _EMAIL.match(line):
            out.append({"kind": "email", "label": "Email", "href": "mailto:" + line, "text": line})
        elif _PHONE.match(line) and sum(ch.isdigit() for ch in line) >= 7:
            digits = re.sub(r"[^\d+]", "", line)
            out.append({"kind": "phone", "label": "Call or text", "href": "tel:" + digits, "text": line})
        elif (url := _link(line)):
            host = urlparse(url).netloc.lower().removeprefix("www.")
            if host.startswith("m.") and host.count(".") >= 2:  # m.facebook.com, not m.me
                host = host[2:]
            kind, label = "link", host
            for k, name, hosts in PLATFORMS:
                if any(host == h or host.endswith("." + h) for h in hosts):
                    kind, label = k, name
                    break
            out.append({"kind": kind, "label": label, "href": url, "text": _handle(url) or line})
        else:
            out.append({"kind": "text", "label": line, "href": None, "text": line})
    return out
