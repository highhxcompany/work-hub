#!/usr/bin/env python3
"""WorkHub server. Run: python3 server.py [--seed]   (PORT env, default 8100)"""
import os, sys, json, re, gzip, threading, time, mimetypes
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
import core, webpush, rzp
from core import ApiError, fail, tx, db

HERE = os.path.dirname(os.path.abspath(__file__)); STATIC = os.path.join(HERE, "static")
DEV_TOPUP = os.environ.get("WORKHUB_DEV_TOPUP") == "1"   # test money: never turn on in production
def build_id():
    import hashlib
    h = hashlib.md5()
    for n in sorted(os.listdir(STATIC)): h.update(("%s%d" % (n, int(os.path.getmtime(os.path.join(STATIC, n))))).encode())
    return h.hexdigest()[:10]
TILES = os.environ.get("WORKHUB_TILE_URL", "")   # e.g. https://tile.openstreetmap.org/{z}/{x}/{y}.png (use a paid tile service for real traffic)
def CSP():
    if rzp.enabled():   # Razorpay Checkout needs its script, a frame, and inline styles it injects
        return "default-src 'self'; img-src 'self' data: blob: https:; style-src 'self' 'unsafe-inline'; script-src 'self' https://checkout.razorpay.com; frame-src https://api.razorpay.com https://checkout.razorpay.com; connect-src 'self' https://lumberjack.razorpay.com https://api.razorpay.com; frame-ancestors 'none'"
    from urllib.parse import urlparse as _up
    u_ = _up(TILES); tile = (u_.scheme + "://" + u_.netloc) if u_.scheme in ("http", "https") else ""
    return "default-src 'self'; img-src 'self' data: blob: %s; style-src 'self'; script-src 'self'; frame-ancestors 'none'" % tile
COOKIE = "wh_session"
SECURE = "; Secure" if os.environ.get("WORKHUB_HTTPS") == "1" else ""   # set WORKHUB_HTTPS=1 behind HTTPS
ROUTES = []
def where(q):
    """(lat, lng) from the request: GPS numbers, or a known city name."""
    try:
        lat, lng = float(q["lat"]), float(q["lng"])
        if 6 <= lat <= 38 and 68 <= lng <= 98: return (lat, lng)
    except (KeyError, ValueError): pass
    return core.city_xy(q.get("near"))
def route(method, pattern, auth="user"):
    def deco(fn): ROUTES.append((method, re.compile("^" + pattern + "$"), auth, fn)); return fn
    return deco

# attempts per IP for login/signup
_tries = {}; _lock = threading.Lock()
def too_many(ip, limit=None, window=300):
    limit = limit or int(os.environ.get("WORKHUB_RATE", "15"))
    t = time.time()
    with _lock:
        a = [x for x in _tries.get(ip, []) if t - x < window]; a.append(t); _tries[ip] = a
        if len(_tries) > 5000: _tries.clear()
        return len(a) > limit

def client_ip(h):
    """Behind your proxy set WORKHUB_TRUST_PROXY=1 so each visitor is counted separately (we use the address your proxy appended last)."""
    if os.environ.get("WORKHUB_TRUST_PROXY") == "1":
        x = (h.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
        if x: return x
    return h.client_address[0]

class H(BaseHTTPRequestHandler):
    server_version = "WorkHub"
    def log_message(self, *a): pass

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 4_500_000: fail(413, "File too large")
        raw = self.rfile.read(n) if n else b""; self.raw_body = raw
        try: return json.loads(raw) if raw else {}
        except ValueError: fail(400, "Bad request")

    def send(self, code, data, ctype="application/json", extra=None, cache=None):
        b = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") or ctype == "application/json" else ""))
        for k, v in {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "X-Frame-Options": "DENY",
                     "Content-Security-Policy": CSP(),
                     **(extra or {})}.items(): self.send_header(k, v)
        if cache: self.send_header("Cache-Control", cache)
        elif ctype == "application/json": self.send_header("Cache-Control", "no-store")
        if len(b) > 800 and "gzip" in (self.headers.get("Accept-Encoding") or "") and (ctype.startswith("text") or ctype in ("application/json", "application/javascript")):
            b = gzip.compress(b, 5); self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(b))); self.end_headers()
        if self.command != "HEAD": self.wfile.write(b)

    def token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE: return v
        return None

    def handle_any(self):
        path = urlparse(self.path); self.q = {k: v[0] for k, v in parse_qs(path.query).items()}
        if self.command == "HEAD": self.command_real = "GET"
        m = "GET" if self.command == "HEAD" else self.command
        try:
            if path.path.startswith("/api/"):
                for meth, rx, auth, fn in ROUTES:
                    mt = rx.match(path.path)
                    if meth == m and mt: return self.run(fn, auth, mt.groups())
                fail(404, "Not found")
            if path.path == "/.well-known/assetlinks.json":
                import re as _re
                pr = [x.strip() for x in os.environ.get("WORKHUB_ANDROID_SHA256", "").split(",") if _re.fullmatch(r"([0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}", x.strip())]
                if not pr: fail(404, "Not set up")
                return self.send(200, [{"relation": ["delegate_permission/common.handle_all_urls"], "target": {"namespace": "android_app", "package_name": os.environ.get("WORKHUB_ANDROID_PACKAGE", "in.workhub.app"), "sha256_cert_fingerprints": pr}}], cache="public, max-age=3600")
            return self.static(path.path)
        except ApiError as e: self.send(e.code, {"error": e.msg})
        except Exception as e:
            sys.stderr.write("error: %r\n" % (e,)); self.send(500, {"error": "Something went wrong. Please try again."})

    def run(self, fn, auth, groups):
        c = db()
        try:
            self.user = None
            if auth == "key":
                k = self.headers.get("X-Api-Key") or ""
                self.user = c.execute("SELECT * FROM users WHERE api_key=? AND role='company' AND suspended=0", (k,)).fetchone() if k else None
                if not self.user: fail(401, "Invalid API key")
            elif auth == "hook": self.user = None
            else:
                self.user = core.user_by_token(c, self.token())
                if self.command != "GET" and self.command != "HEAD" and self.headers.get("X-Requested-With") != "workhub": fail(403, "Bad request")
                if auth != "none" and not self.user: fail(401, "Please log in")
                if auth == "admin" and not self.user["is_admin"]: fail(403, "Admins only")
            c.close(); c = None
            self.reply = None
            r = fn(self, self.user, *groups)
            if self.reply: self.send(self.reply[0], self.reply[1], extra=self.reply[2])
            return r
        finally:
            if c: c.close()

    def static(self, p):
        if p == "/": p = "/index.html"
        elif not re.match(r"^/[\w.\-]+$", p) : p = "/index.html"
        f = os.path.join(STATIC, p.lstrip("/"))
        if not os.path.isfile(f): f = os.path.join(STATIC, "index.html")
        ct = mimetypes.guess_type(f)[0] or "application/octet-stream"
        if f.endswith(".js"): ct = "application/javascript"
        if f.endswith(".webmanifest"): ct = "application/manifest+json"
        with open(f, "rb") as fh: data = fh.read()
        self.send(200, data, ct, cache="no-cache", extra={"Service-Worker-Allowed": "/"} if f.endswith("sw.js") else None)

    do_GET = do_POST = do_PUT = do_HEAD = handle_any

def out(h, data, code=200, headers=None): h.reply = (code, data, headers)   # sent only after the database commit

# ---------- auth ----------
@route("POST", "/api/signup", "none")
def r_signup(h, u):
    if too_many(client_ip(h)): fail(429, "Too many tries. Wait a few minutes.")
    d = h.body()
    with tx() as c:
        core.signup(c, d); tok, user = core.login(c, d.get("email"), d.get("password"))
        out(h, core.me_out(c, user), 201, {"Set-Cookie": ("%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000" % (COOKIE, tok)) + SECURE})

@route("POST", "/api/login", "none")
def r_login(h, u):
    if too_many(client_ip(h)): fail(429, "Too many tries. Wait a few minutes.")
    d = h.body()
    if too_many("em:" + str(d.get("email", "")).strip().lower()[:100], limit=10, window=900): fail(429, "Too many tries for this account. Wait 15 minutes.")   # stops guessing one person's password from many addresses
    with tx() as c:
        tok, user = core.login(c, d.get("email"), d.get("password"))
        out(h, core.me_out(c, user), 200, {"Set-Cookie": ("%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000" % (COOKIE, tok)) + SECURE})

@route("POST", "/api/logout", "none")
def r_logout(h, u):
    t = h.token()
    if t:
        with tx() as c: c.execute("DELETE FROM sessions WHERE th=?", (core.sha(t),))
    out(h, {"ok": True}, 200, {"Set-Cookie": COOKIE + "=; Path=/; Max-Age=0"})

@route("GET", "/api/me", "none")
def r_me(h, u):
    with db() as c: out(h, {"user": core.me_out(c, u) if u else None, "fee_pct": core.FEE_PCT, "dev_topup": DEV_TOPUP and not rzp.enabled(), "pay_online": rzp.enabled(), "tiles": TILES})

@route("PUT", "/api/me")
def r_me_put(h, u):
    d = h.body()
    with tx() as c:
        c.execute("UPDATE users SET name=?, phone=?, city=?, skills=?, bio=? WHERE id=?", (str(d.get("name", u["name"]))[:60] or u["name"], str(d.get("phone", ""))[:15],
                  str(d.get("city", ""))[:40], str(d.get("skills", ""))[:200], str(d.get("bio", ""))[:500], u["id"]))
        if "alerts" in d: c.execute("UPDATE users SET alerts=? WHERE id=?", (1 if d["alerts"] else 0, u["id"]))
        if d.get("clear_location"): c.execute("UPDATE users SET lat=NULL, lng=NULL WHERE id=?", (u["id"],))
        elif d.get("lat") not in (None, ""):
            try:
                la, ln = round(float(d["lat"]), 2), round(float(d["lng"]), 2)   # about 1 km: enough for alerts, not a home address
                if 6 <= la <= 38 and 68 <= ln <= 98: c.execute("UPDATE users SET lat=?, lng=? WHERE id=?", (la, ln, u["id"]))
            except (TypeError, ValueError): pass
        out(h, core.me_out(c, c.execute("SELECT * FROM users WHERE id=?", (u["id"],)).fetchone()))

# ---------- jobs ----------
@route("GET", "/api/jobs", "none")
def r_jobs(h, u):
    q = h.q; sql = "SELECT * FROM jobs WHERE status='open' AND expires_at>?"; args = [core.now()]
    if q.get("kind") in ("field", "tech"): sql += " AND kind=?"; args.append(q["kind"])
    if q.get("city"): sql += " AND LOWER(city) LIKE ?"; args.append("%" + q["city"].lower()[:40] + "%")
    if q.get("q"): sql += " AND (LOWER(title) LIKE ? OR LOWER(skills) LIKE ?)"; s = "%" + q["q"].lower()[:40] + "%"; args += [s, s]
    at = where(q)
    sql += " ORDER BY id DESC LIMIT 300"
    with db() as c:
        rows = [core.job_out(c, j, u, at=at) for j in c.execute(sql, args)]
    if at:
        try: rad = float(q.get("radius") or 0)
        except ValueError: rad = 0
        if rad: rows = [r for r in rows if r.get("distance_km") is not None and r["distance_km"] <= rad]
        rows.sort(key=lambda r: (r.get("distance_km") is None, r.get("distance_km") or 0))
    out(h, {"jobs": rows[:60]})

@route("GET", r"/api/jobs/(\d+)", "none")
def r_job(h, u, jid):
    with db() as c:
        j = core.job_row(c, int(jid)); o = core.job_out(c, j, u, detail=True, at=where(h.q))
        if u and (u["id"] == j["company_id"] or u["is_admin"]) and j["kind"] == "tech": o["applications"] = core.applications(c, u, j["id"])
        out(h, o)

@route("GET", r"/api/users/(\d+)", "none")
def r_user(h, u, uid):
    with db() as c: out(h, core.profile_out(c, int(uid)))

@route("GET", "/api/my/jobs")
def r_my(h, u):
    with db() as c:
        col = "company_id" if u["role"] == "company" else "worker_id"
        out(h, {"jobs": [core.job_out(c, j, u) for j in c.execute("SELECT * FROM jobs WHERE %s=? ORDER BY id DESC LIMIT 100" % col, (u["id"],))]})

@route("POST", "/api/jobs")
def r_post(h, u):
    with tx() as c: out(h, {"id": core.post_job(c, u, h.body())}, 201)

def act(name, fn):
    @route("POST", r"/api/jobs/(\d+)/" + name)
    def _r(h, u, jid):
        with tx() as c:
            fn(c, u, int(jid), h.body()); out(h, {"ok": True})
act("review", lambda c, u, j, d: core.rate_job(c, u, j, d))
act("claim", lambda c, u, j, d: core.claim(c, u, j))
act("apply", lambda c, u, j, d: core.apply(c, u, j, d))
act("hire", lambda c, u, j, d: core.hire(c, u, j, int(d.get("app_id") or 0)))
act("submit", lambda c, u, j, d: core.submit(c, u, j, d))
act("approve", lambda c, u, j, d: core.approve(c, u, j, d))
act("reject", lambda c, u, j, d: core.reject(c, u, j, d))
act("cancel", lambda c, u, j, d: core.cancel(c, u, j))
act("abandon", lambda c, u, j, d: core.abandon(c, u, j))

@route("POST", r"/api/jobs/(\d+)/location")
def r_loc_post(h, u, jid):
    with tx() as c: core.track_post(c, u, int(jid), h.body()); out(h, {"ok": True})

@route("GET", r"/api/jobs/(\d+)/location")
def r_loc_get(h, u, jid):
    with db() as c: out(h, core.track_get(c, u, int(jid)))

@route("GET", r"/api/jobs/(\d+)/photo")
def r_photo(h, u, jid):
    with db() as c:
        j = core.job_row(c, int(jid))
        if u["id"] not in (j["company_id"], j["worker_id"]) and not u["is_admin"]: fail(403, "Not allowed")
        if not j["photo"]: fail(404, "No photo")
        p = bytes(j["photo"]); ct = "image/png" if p[:4] == b"\x89PNG" else "image/webp" if p[:4] == b"RIFF" else "image/jpeg"
        h.send(200, p, ct, cache="private, max-age=3600"); h.reply = None

# ---------- wallet ----------
@route("GET", "/api/wallet")
def r_wallet(h, u):
    with db() as c:
        out(h, {"balance": core.balance(c, u["id"]), "withdrawable": core.withdrawable(c, u["id"]), "hold_hours": core.PAYOUT_HOLD_HOURS, "auto_payouts": rzp.auto_payouts(), "ledger": core.ledger_out(c, u["id"]),
                "payouts": [dict(r) for r in c.execute("SELECT id,amount,upi,status,ts FROM payouts WHERE user_id=? ORDER BY id DESC LIMIT 20", (u["id"],))]})

@route("POST", "/api/wallet/topup")
def r_topup(h, u):
    if rzp.enabled() or not DEV_TOPUP: fail(403, "Online payment is not switched on yet. Ask support to add money to your wallet.")
    with tx() as c: core.topup(c, u["id"], h.body().get("amount")); out(h, {"balance": core.balance(c, u["id"])})

@route("POST", "/api/wallet/order")
def r_order(h, u):
    if u["role"] != "company": fail(403, "Only companies add money")
    if not rzp.enabled(): fail(403, "Online payment is not switched on yet.")
    d = h.body()
    with db() as c: amt = core.topup_start(c, u, d.get("amount"), None)
    try: o = rzp.create_order(amt, "wh-%d-%d" % (u["id"], core.now()))
    except rzp.RzpError as e: fail(502, "Payment could not start: " + e.msg)
    with tx() as c: core.topup_record(c, u["id"], o["id"], amt)
    out(h, {"order_id": o["id"], "amount": amt, "key": rzp.cfg("RAZORPAY_KEY_ID"), "name": u["name"], "email": u["email"]})

@route("POST", "/api/wallet/verify")
def r_verify(h, u):
    d = h.body(); oid, pid = str(d.get("order_id", "")), str(d.get("payment_id", ""))
    if not rzp.verify_checkout(oid, pid, d.get("signature")): fail(400, "Payment could not be confirmed")
    with tx() as c:
        t = c.execute("SELECT user_id FROM topups WHERE order_id=?", (oid,)).fetchone()
        if not t or t["user_id"] != u["id"]: fail(404, "Order not found")
        core.topup_paid(c, oid, pid); out(h, {"balance": core.balance(c, u["id"])})

@route("POST", "/api/webhooks/razorpay", "hook")
def r_hook(h, u):
    h.body()
    if not rzp.verify_webhook(h.raw_body, h.headers.get("X-Razorpay-Signature")): fail(400, "Bad signature")
    ev = json.loads(h.raw_body or b"{}"); name = ev.get("event", ""); pl = ev.get("payload", {})
    with tx() as c:
        if name in ("payment.captured", "order.paid"):
            e = (pl.get("payment") or {}).get("entity") or {}
            if e.get("order_id") and e.get("id"): core.topup_paid(c, e["order_id"], e["id"], e.get("amount"))
        elif name.startswith("payout."):
            e = (pl.get("payout") or {}).get("entity") or {}
            row = c.execute("SELECT id FROM payouts WHERE ref=?", (e.get("id"),)).fetchone() if e.get("id") else None
            if row:
                try:
                    if name == "payout.processed": core.payout_decide(c, row["id"], True, webhook=True)
                    elif name in ("payout.failed", "payout.rejected", "payout.cancelled"): core.payout_decide(c, row["id"], False, webhook=True)
                    elif name == "payout.reversed": core.payout_decide(c, row["id"], False, webhook=True, reversal=True)
                except ApiError: pass
    out(h, {"ok": True})

@route("POST", "/api/payouts")
def r_payout(h, u):
    with tx() as c: core.request_payout(c, u, h.body()); out(h, {"balance": core.balance(c, u["id"])}, 201)

# ---------- admin ----------
@route("GET", "/api/admin/summary", "admin")
def r_adm(h, u):
    with db() as c:
        q = lambda s: c.execute(s).fetchone()[0]
        out(h, {"users": {r: q("SELECT COUNT(*) FROM users WHERE role='%s'" % r) for r in core.ROLES},
                "jobs": {s: q("SELECT COUNT(*) FROM jobs WHERE status='%s'" % s) for s in ("open", "assigned", "submitted", "approved", "disputed")},
                "fees_earned": core.balance(c, core.PLATFORM),
                "held": q("SELECT COALESCE(SUM(CASE WHEN status='open' THEN pay ELSE pay_final END),0) FROM jobs WHERE status IN ('open','assigned','submitted','disputed')"),
                "payouts": [dict(r) for r in c.execute("SELECT p.*, u.name FROM payouts p JOIN users u ON u.id=p.user_id WHERE p.status='requested' ORDER BY p.id")],
                "disputes": [core.job_out(c, j, u) for j in c.execute("SELECT * FROM jobs WHERE status='disputed'")]})

@route("POST", r"/api/admin/payouts/(\d+)/(paid|reject)", "admin")
def r_adm_pay(h, u, pid, what):
    with tx() as c: core.payout_decide(c, int(pid), what == "paid"); out(h, {"ok": True})

@route("POST", r"/api/admin/jobs/(\d+)/resolve", "admin")
def r_adm_res(h, u, jid):
    with tx() as c: core.resolve(c, int(jid), bool(h.body().get("pay_worker"))); out(h, {"ok": True})

@route("POST", "/api/admin/credit", "admin")
def r_adm_credit(h, u):
    d = h.body()
    with tx() as c:
        t = c.execute("SELECT id FROM users WHERE email=?", (str(d.get("email", "")).lower(),)).fetchone()
        if not t: fail(404, "No user with that email")
        core.topup(c, t["id"], d.get("amount"), "Added by support (admin #%d)" % u["id"]); out(h, {"ok": True})

@route("POST", r"/api/admin/users/(\d+)/(pause|resume)", "admin")
def r_adm_user(h, u, uid, what):
    with tx() as c:
        c.execute("UPDATE users SET suspended=? WHERE id=? AND is_admin=0", (1 if what == "pause" else 0, int(uid)))
        if what == "pause": c.execute("DELETE FROM sessions WHERE user_id=?", (int(uid),))
        out(h, {"ok": True})

# ---------- alerts, ID check, chat, price guide ----------
@route("GET", "/api/notifications")
def r_notes(h, u):
    with tx() as c: out(h, {"notes": core.notes_out(c, u["id"])})

@route("GET", "/api/unread")
def r_unread(h, u):
    with db() as c: out(h, {"unread": core.unread(c, u["id"]), "messages": c.execute("SELECT COUNT(*) FROM messages m JOIN jobs j ON j.id=m.job_id WHERE m.read=0 AND m.from_id!=? AND (m.peer_id=? OR j.company_id=?)", (u["id"], u["id"], u["id"])).fetchone()[0]})

@route("GET", "/api/kyc")
def r_kyc(h, u):
    with db() as c: out(h, core.kyc_status(c, u["id"]))

@route("POST", "/api/kyc")
def r_kyc_post(h, u):
    with tx() as c: core.submit_kyc(c, u, h.body()); out(h, {"status": "pending"}, 201)

@route("GET", r"/api/kyc/(\d+)/(selfie|id)")
def r_kyc_img(h, u, uid, which):
    with db() as c:
        if which == "id" and not u["is_admin"]: fail(403, "Not allowed")
        if which == "selfie" and not core.can_see_selfie(c, u, int(uid)) : fail(403, "Not allowed")
        r = c.execute("SELECT %s FROM kyc WHERE user_id=?" % ("id_photo" if which == "id" else "selfie"), (int(uid),)).fetchone()
        if not r or not r[0]: fail(404, "No photo")
        p = bytes(r[0]); h.send(200, p, "image/png" if p[:4] == b"\x89PNG" else "image/webp" if p[:4] == b"RIFF" else "image/jpeg", cache="private, max-age=300")

@route("GET", r"/api/jobs/(\d+)/messages")
def r_msgs(h, u, jid):
    with tx() as c: out(h, core.chat_get(c, u, int(jid), h.q.get("with")))

@route("POST", r"/api/jobs/(\d+)/messages")
def r_msg_send(h, u, jid):
    with tx() as c: core.chat_send(c, u, int(jid), h.body()); out(h, {"ok": True}, 201)

@route("GET", r"/api/jobs/(\d+)/threads")
def r_threads(h, u, jid):
    with db() as c: out(h, {"threads": core.chat_threads(c, u, int(jid))})

@route("GET", "/api/price-guide", "none")
def r_guide(h, u):
    with db() as c: out(h, {"guide": core.guide(c, h.q.get("category"), h.q.get("qty"), h.q.get("city")),
                            "categories": {k: {"kind": v["kind"], "label": v["label"], "unit": v.get("unit")} for k, v in core.CATS.items()}})

@route("GET", "/api/admin/kyc", "admin")
def r_adm_kyc(h, u):
    with db() as c:
        out(h, {"pending": [{**dict(r), "name": r["name"]} for r in c.execute("SELECT k.user_id,k.id_type,k.last4,k.ts,u.name,u.city FROM kyc k JOIN users u ON u.id=k.user_id WHERE k.status='pending' ORDER BY k.ts")],
                "unsent": c.execute("SELECT COUNT(*) FROM outbox WHERE status IN ('new','failed')").fetchone()[0]})

@route("POST", r"/api/admin/kyc/(\d+)/(approve|reject)", "admin")
def r_adm_kyc_do(h, u, uid, what):
    with tx() as c: core.kyc_decide(c, int(uid), what == "approve", h.body().get("reason", "")); out(h, {"ok": True})

# ---------- phone alerts (web push) ----------
@route("GET", "/api/push/key", "none")
def r_pkey(h, u):
    with tx() as c: out(h, {"key": webpush.public_b64(c)})

@route("POST", "/api/push/subscribe")
def r_psub(h, u):
    ep = h.body().get("endpoint")
    if not (isinstance(ep, str) and webpush.endpoint_ok(ep)): fail(400, "This browser's push address is not supported")
    with tx() as c:
        if c.execute("SELECT COUNT(*) FROM push_subs WHERE user_id=?", (u["id"],)).fetchone()[0] >= 10: fail(409, "Too many devices. Turn alerts off on one first.")
        c.execute("INSERT INTO push_subs(user_id,endpoint,created) VALUES(?,?,?) ON CONFLICT(endpoint) DO UPDATE SET user_id=excluded.user_id", (u["id"], ep, core.now()))
        out(h, {"ok": True})

@route("POST", "/api/push/unsubscribe")
def r_punsub(h, u):
    with tx() as c: c.execute("DELETE FROM push_subs WHERE user_id=? AND endpoint=?", (u["id"], str(h.body().get("endpoint") or ""))); out(h, {"ok": True})

@route("POST", "/api/push/peek", "none")
def r_ppeek(h, u):
    """The service worker asks what the news is. It cannot log in, so its secret push address proves which device it is."""
    ep = str(h.body().get("endpoint") or "")
    with db() as c:
        sub = c.execute("SELECT user_id FROM push_subs WHERE endpoint=?", (ep,)).fetchone()
        if not sub: fail(404, "Unknown device")
        n = c.execute("SELECT text, link FROM notes WHERE user_id=? AND read=0 ORDER BY id DESC LIMIT 1", (sub["user_id"],)).fetchone()
    out(h, {"title": "WorkHub", "body": n["text"], "link": n["link"] or "#/alerts"} if n else {"title": "WorkHub", "body": "You have a new update.", "link": "#/alerts"})

@route("GET", "/api/meta", "none")
def r_meta(h, u): out(h, {"build": build_id()})

# ---------- company API (so RiceHub or any system can create jobs) ----------
@route("POST", "/api/v1/jobs", "key")
def v1_post(h, u):
    d = h.body()
    with tx() as c: jid = core.post_job(c, u, d, ref=d.get("ref"), webhook=d.get("webhook_url")); out(h, {"id": jid}, 201)

@route("GET", r"/api/v1/jobs/(\d+)", "key")
def v1_get(h, u, jid):
    with db() as c:
        j = core.job_row(c, int(jid))
        if j["company_id"] != u["id"]: fail(404, "Job not found")
        out(h, {"id": j["id"], "ref": j["ref"], "status": j["status"], "title": j["title"], "pay": j["pay"], "note": j["note"], "link": j["link"], "has_photo": bool(j["photo"])})

def background():
    while True:
        try:
            core.tick(); core.process_payouts(); webpush.process_queue(db, tx); core.send_hooks(os.environ.get("WORKHUB_HOOK_ANY") == "1"); core.send_outbox()
        except Exception as e: sys.stderr.write("background: %r\n" % (e,))
        time.sleep(30)

def seed():
    import core as k
    with tx() as c:
        if c.execute("SELECT 1 FROM users").fetchone(): return
        co = k.signup(c, dict(email="company@demo.com", password="demo1234", role="company", name="Sharma Traders", city="Hyderabad", phone="9000000001"))
        k.signup(c, dict(email="worker@demo.com", password="demo1234", role="worker", name="Ravi Kumar", city="Hyderabad", phone="9000000002"))
        k.signup(c, dict(email="newbie@demo.com", password="demo1234", role="worker", name="Suresh New", city="Hyderabad", phone="9000000005"))
        c.execute("UPDATE users SET verified=1 WHERE email='worker@demo.com'")
        k.signup(c, dict(email="dev@demo.com", password="demo1234", role="developer", name="Anita Rao", city="Pune", skills="python, react", phone="9000000003"))
        mn = k.signup(c, dict(email="manish@demo.com", password="demo1234", role="company", name="Manish", city="Hyderabad", phone="9000000009"))
        salt = k.secrets.token_hex(16)
        c.execute("UPDATE users SET email='manish', is_admin=1, salt=?, pw=? WHERE id=?", (salt, k.hash_pw("1234", salt), mn))   # demo database only: name manish, password 1234
        k.topup(c, mn, 50000)
        ad = k.signup(c, dict(email="admin@demo.com", password="demo1234", role="worker", name="Admin", city=""))
        c.execute("UPDATE users SET is_admin=1 WHERE id=?", (ad,))
        k.topup(c, co, 50000)
        k.post_job(c, c.execute("SELECT * FROM users WHERE id=?", (co,)).fetchone(), dict(kind="field", title="Deliver 20 bags of rice to a shop in Secunderabad", descr="Pick up from the Begum Bazaar godown and hand over to the shop. Take a photo of the signed delivery slip.", pay=600, city="Hyderabad", due_hours=24))
        k.post_job(c, c.execute("SELECT * FROM users WHERE id=?", (co,)).fetchone(), dict(kind="tech", title="Simple stock sheet web page", descr="Build a one page website where staff enter stock in and out and see today's total.", pay=8000, city="Remote", skills="html, javascript"))

if __name__ == "__main__":
    core.init()
    if "--seed" in sys.argv: seed()
    threading.Thread(target=background, daemon=True).start()
    port = int(os.environ.get("PORT", "8100"))
    print("WorkHub on http://127.0.0.1:%d" % port)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
