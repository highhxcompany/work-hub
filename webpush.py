"""Phone / browser push alerts using the standard Web Push protocol, standard library only.

How it works: each browser gives us a private push address (an 'endpoint') at Google, Mozilla, Apple or Microsoft.
We POST an empty, signed (VAPID) message to that address. The service worker then wakes up, asks /api/push/peek what
the news is, and shows it. No payload encryption is needed, so no extra library. Works in Chrome/Edge/Firefox on Android
and desktop, in the installed Android app (Trusted Web Activity), and on iPhone when the site is added to the Home Screen.
"""
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

# ---- NIST P-256 (the curve VAPID uses), affine arithmetic. Slow-ish (~15 ms) but simple to check by eye.
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
A = P - 3
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296, 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    (x1, y1), (x2, y2) = p, q
    if x1 == x2:
        if (y1 + y2) % P == 0:
            return None
        m = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (m * m - x1 - x2) % P
    return x3, (m * (x1 - x3) - y1) % P


def _mul(k, pt=G):
    out = None
    while k:
        if k & 1:
            out = _add(out, pt)
        pt = _add(pt, pt)
        k >>= 1
    return out


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def public_key(d):
    x, y = _mul(d)
    return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def sign_es256(d, msg):
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(N - 1) + 1
        r = _mul(k)[0] % N
        if r == 0:
            continue
        s = pow(k, -1, N) * (z + r * d) % N
        if s:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def vapid_jwt(d, audience, contact):
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = b64u(json.dumps({"aud": audience, "exp": int(time.time()) + 12 * 3600, "sub": contact}, separators=(",", ":")).encode())
    return f"{head}.{body}.{b64u(sign_es256(d, f'{head}.{body}'.encode()))}"


# ---- our keys (made once, kept in the database)
def keys(c):
    r = c.execute("SELECT v FROM meta WHERE k='vapid_private'").fetchone()
    if not r:
        c.execute("INSERT OR IGNORE INTO meta(k,v) VALUES('vapid_private',?)", (format(secrets.randbelow(N - 1) + 1, "064x"),))
        r = c.execute("SELECT v FROM meta WHERE k='vapid_private'").fetchone()
    d = int(r["v"], 16)
    return d, public_key(d)

def public_b64(c): return b64u(keys(c)[1])

# ---- which addresses we are willing to call (they come from users, so never fetch just anything)
ALLOWED_SUFFIXES = ("fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com")

def endpoint_ok(url):
    if os.environ.get("WORKHUB_PUSH_ALLOW_ANY") == "1":     # tests only
        return url.startswith(("http://", "https://"))
    u = urlparse(url)
    return u.scheme == "https" and len(url) <= 600 and bool(u.hostname) and any(u.hostname == s or u.hostname.endswith("." + s) for s in ALLOWED_SUFFIXES)

def send(d, pub, endpoint):
    """Returns 'ok', 'gone' (browser unsubscribed: delete it), 'retry' or 'failed'."""
    u = urlparse(endpoint)
    contact = os.environ.get("WORKHUB_PUSH_CONTACT", "mailto:support@workhub.example")
    req = urllib.request.Request(endpoint, data=b"", method="POST", headers={
        "Authorization": f"vapid t={vapid_jwt(d, f'{u.scheme}://{u.netloc}', contact)}, k={b64u(pub)}", "TTL": "86400", "Urgency": "high", "Content-Length": "0"})
    try:
        with urllib.request.urlopen(req, timeout=6): return "ok"
    except urllib.error.HTTPError as e:
        return "gone" if e.code in (404, 410) else "retry" if e.code in (429, 500, 502, 503, 504) else "failed"
    except Exception as e:
        sys.stderr.write(f"push error: {type(e).__name__}\n"); return "retry"

def process_queue(db, tx):
    """Send waiting alerts. Network calls happen outside the database lock."""
    t = int(time.time())
    with db() as c:
        d, pub = keys(c) if c.execute("SELECT 1 FROM meta WHERE k='vapid_private'").fetchone() else (None, None)
        jobs = [(q["id"], q["created_at"], [(s["id"], s["endpoint"]) for s in c.execute("SELECT id, endpoint FROM push_subs WHERE user_id=?", (q["user_id"],))])
                for q in c.execute("SELECT id, user_id, created_at FROM push_queue ORDER BY id LIMIT 50").fetchall()]
    if not jobs: return
    if d is None:
        with tx() as c: d, pub = keys(c)
    done, gone = [], []
    for qid, created, subs in jobs:
        res = []
        for sid, ep in subs:
            r = send(d, pub, ep); res.append(r)
            if r == "gone": gone.append(sid)
        if "retry" in res and t - created < 1800: continue      # try again next round, for up to 30 minutes
        done.append(qid)
    with tx() as c:
        for sid in gone: c.execute("DELETE FROM push_subs WHERE id=?", (sid,))
        for qid in done: c.execute("DELETE FROM push_queue WHERE id=?", (qid,))
