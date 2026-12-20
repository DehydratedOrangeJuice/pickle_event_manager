"""Small security helpers: CSRF tokens, rate limits, upload checks, CSV escaping.

Everything here is in memory and per process. That is enough for one small app
(under 100 users at peak). If the app ever runs several gunicorn workers, each
worker keeps its own counters, so the real limit is a few times higher.
"""
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

from flask import abort, request, session

# ---- CSRF ----
CSRF_FIELD = "csrf_token"


def csrf_token():
    tok = session.get(CSRF_FIELD)
    if not tok:
        tok = secrets.token_urlsafe(32)
        session[CSRF_FIELD] = tok
    return tok


def check_csrf():
    """Call before every POST. Aborts with 400 on a missing or wrong token."""
    sent = request.form.get(CSRF_FIELD, "")
    good = session.get(CSRF_FIELD, "")
    if not good or not sent or not hmac.compare_digest(sent, good):
        abort(400, "Your form expired. Go back, reload the page and try again.")


# ---- rate limits ----
class RateLimiter:
    """Allows `limit` hits per `window` seconds for each key (e.g. an IP address)."""

    def __init__(self, limit, window):
        self.limit, self.window = limit, window
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def _trim(self, q, t):
        while q and q[0] <= t - self.window:
            q.popleft()

    def blocked(self, key):
        with self.lock:
            q = self.hits.get(key)  # .get: checking must not add a key
            if not q:
                return False
            self._trim(q, time.monotonic())
            return len(q) >= self.limit

    def hit(self, key):
        with self.lock:
            q = self.hits[key]
            t = time.monotonic()
            self._trim(q, t)
            q.append(t)
            if len(self.hits) > 10000:  # keep memory bounded: drop keys with no recent hits
                for k in list(self.hits):
                    self._trim(self.hits[k], t)
                    if not self.hits[k]:
                        del self.hits[k]
                if len(self.hits) > 9000:  # still too many (a flood of addresses): drop the oldest,
                    # down to 9,000 so this sort doesn't run again on the very next hit
                    for k in sorted(self.hits, key=lambda k: self.hits[k][-1])[:len(self.hits) - 9000]:
                        del self.hits[k]

    def reset(self, key):
        with self.lock:
            self.hits.pop(key, None)


def client_ip():
    # On Render the app sits behind one proxy; ProxyFix in app.py sets remote_addr from it.
    return request.remote_addr or "unknown"


def password_ok(given, expected):
    """Constant-time check. Both sides are hashed first so the time doesn't hint at the length."""
    if not expected or not isinstance(given, str):
        return False
    digest = lambda s: hashlib.sha256(s.encode("utf-8", "surrogatepass")).digest()  # noqa: E731
    return hmac.compare_digest(digest(given), digest(expected))


def admin_stamp(password, secret_key):
    """What a logged-in session carries instead of a plain True: tied to the current admin
    password, so changing ADMIN_PASSWORD logs every open admin session out."""
    if not password:
        return None
    return hmac.new(str(secret_key).encode(), b"admin:" + password.encode("utf-8", "surrogatepass"),
                    hashlib.sha256).hexdigest()[:32]


# ---- uploads ----
MAX_QR_BYTES = 2 * 1024 * 1024
_IMAGE_TYPES = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
]


def image_type(data):
    """The MIME type of a PNG, JPEG, GIF or WebP image, or None for anything else."""
    if not data:
        return None
    for magic, mime in _IMAGE_TYPES:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# ---- CSV ----
def csv_safe(value):
    """Stop spreadsheet apps from running a cell as a formula."""
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s
