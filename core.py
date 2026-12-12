"""WorkHub core: database, money rules and job flow. Standard library only.
All money is stored in paise (integer). 1 rupee = 100 paise."""
import os, re, json, time, hashlib, hmac, secrets, sqlite3, base64, threading
import urllib.request, ipaddress, socket
from urllib.parse import urlparse

DB_PATH = os.environ.get("WORKHUB_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "workhub.db"))
FEE_PCT = int(os.environ.get("WORKHUB_FEE_PCT", "10"))      # taken from the worker's pay, shown up front
AUTO_APPROVE_HOURS = 72     # company silent after proof -> worker is paid
MAX_REVISIONS = 2           # after this a rejected job goes to admin
MAX_ACTIVE = 3              # jobs one worker can hold at once
GRACE_HOURS = 24            # late by this much -> job goes back to open
MIN_PAYOUT = 10000          # Rs 100
PAYOUT_HOLD_HOURS = int(os.environ.get("WORKHUB_PAYOUT_HOLD_HOURS", "24"))   # new earnings can be withdrawn after this long
MAX_PHOTO = 1_500_000
ID_REQUIRED_ABOVE = int(os.environ.get("WORKHUB_ID_REQUIRED_ABOVE", "300")) * 100   # field jobs paying this or more need a verified ID
NEAR_KM = 15                # farther than this we tell the worker it is far
MSG_WEBHOOK = os.environ.get("WORKHUB_MSG_WEBHOOK")   # your WhatsApp/SMS sender; unset = messages are only logged
from cities import city_xy
import rzp
PLATFORM = 0                # ledger user id for platform fees
ROLES = ("company", "worker", "developer")
UPI = re.compile(r"^[\w.\-]{2,40}@[A-Za-z]{2,20}$")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,20}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, pw TEXT, salt TEXT, name TEXT,
 phone TEXT, role TEXT, city TEXT, skills TEXT DEFAULT '', bio TEXT DEFAULT '', api_key TEXT, is_admin INTEGER DEFAULT 0,
 suspended INTEGER DEFAULT 0, strikes INTEGER DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS sessions(th TEXT PRIMARY KEY, user_id INTEGER, created INTEGER);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, company_id INTEGER, kind TEXT, title TEXT, descr TEXT, city TEXT,
 pay INTEGER, pay_final INTEGER, status TEXT, worker_id INTEGER, expires_at INTEGER, due_hours INTEGER, due_at INTEGER,
 created INTEGER, assigned_at INTEGER, submitted_at INTEGER, done_at INTEGER, note TEXT, link TEXT, photo BLOB,
 reject_reason TEXT, revisions INTEGER DEFAULT 0, webhook TEXT, ref TEXT, skills TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS apps(id INTEGER PRIMARY KEY, job_id INTEGER, dev_id INTEGER, msg TEXT, price INTEGER, status TEXT DEFAULT 'pending', created INTEGER, UNIQUE(job_id,dev_id));
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, user_id INTEGER, job_id INTEGER, kind TEXT, amount INTEGER, note TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS payouts(id INTEGER PRIMARY KEY, user_id INTEGER, amount INTEGER, upi TEXT, status TEXT DEFAULT 'requested', ts INTEGER);
CREATE TABLE IF NOT EXISTS reviews(job_id INTEGER, from_id INTEGER, to_id INTEGER, stars INTEGER, text TEXT, ts INTEGER, PRIMARY KEY(job_id,from_id));
CREATE TABLE IF NOT EXISTS hooks(id INTEGER PRIMARY KEY, url TEXT, body TEXT, tries INTEGER DEFAULT 0, next_at INTEGER, done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, user_id INTEGER, text TEXT, link TEXT, read INTEGER DEFAULT 0, ts INTEGER);
CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY, user_id INTEGER, to_phone TEXT, text TEXT, kind TEXT, status TEXT DEFAULT 'new', tries INTEGER DEFAULT 0, ts INTEGER);
CREATE TABLE IF NOT EXISTS kyc(user_id INTEGER PRIMARY KEY, id_type TEXT, last4 TEXT, id_photo BLOB, selfie BLOB, status TEXT, reason TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, job_id INTEGER, peer_id INTEGER, from_id INTEGER, body TEXT, ts INTEGER, read INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS push_subs(id INTEGER PRIMARY KEY, user_id INTEGER, endpoint TEXT UNIQUE, created INTEGER);
CREATE TABLE IF NOT EXISTS push_queue(id INTEGER PRIMARY KEY, user_id INTEGER, created_at INTEGER);
CREATE TABLE IF NOT EXISTS topups(order_id TEXT PRIMARY KEY, user_id INTEGER, amount INTEGER, status TEXT DEFAULT 'created', payment_id TEXT UNIQUE, ts INTEGER);
CREATE TABLE IF NOT EXISTS rzp_fund(user_id INTEGER PRIMARY KEY, contact_id TEXT, fa_id TEXT, upi TEXT);
CREATE TABLE IF NOT EXISTS track(id INTEGER PRIMARY KEY, job_id INTEGER, lat REAL, lng REAL, acc REAL, ts INTEGER);
CREATE INDEX IF NOT EXISTS t_job ON track(job_id,id);
CREATE INDEX IF NOT EXISTS m_thread ON messages(job_id,peer_id); CREATE INDEX IF NOT EXISTS n_user ON notes(user_id,read);
CREATE INDEX IF NOT EXISTS j_status ON jobs(status,kind); CREATE INDEX IF NOT EXISTS l_user ON ledger(user_id);
"""

class ApiError(Exception):
    def __init__(self, code, msg): self.code, self.msg = code, msg

def now(): return int(time.time())

class Conn(sqlite3.Connection):
    def __exit__(self, *a): self.close(); return False   # "with db() as c" closes the connection

def db():
    c = sqlite3.connect(DB_PATH, timeout=20, isolation_level=None, factory=Conn)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA busy_timeout=20000")
    return c

MIGRATE = [("users", "lat REAL"), ("users", "lng REAL"), ("users", "alerts INTEGER DEFAULT 1"), ("users", "verified INTEGER DEFAULT 0"),
           ("payouts", "ref TEXT"), ("payouts", "tries INTEGER DEFAULT 0"), ("payouts", "manual INTEGER DEFAULT 0"), ("jobs", "late INTEGER DEFAULT 0"), ("jobs", "category TEXT"), ("jobs", "qty REAL"), ("jobs", "lat REAL"), ("jobs", "lng REAL")]

def init():
    c = db(); c.executescript(SCHEMA)
    for t, col in MIGRATE:
        try: c.execute("ALTER TABLE %s ADD COLUMN %s" % (t, col))
        except sqlite3.OperationalError: pass
    c.close()

class tx:
    """with tx() as c: ... all or nothing, writers take turns."""
    def __enter__(self):
        self.c = db(); self.c.execute("BEGIN IMMEDIATE"); return self.c
    def __exit__(self, et, ev, tb):
        self.c.execute("ROLLBACK" if et else "COMMIT"); self.c.close(); return False

def fail(code, msg): raise ApiError(code, msg)

# ---------- people ----------
def hash_pw(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
def sha(x): return hashlib.sha256(x.encode()).hexdigest()

def signup(c, d):
    email = str(d.get("email", "")).strip().lower(); pw = str(d.get("password", ""))
    role = d.get("role")
    if not EMAIL.match(email): fail(400, "Enter a valid email")
    if len(pw) < 8: fail(400, "Password needs at least 8 characters")
    if role not in ROLES: fail(400, "Choose company, worker or developer")
    name = str(d.get("name", "")).strip()[:60]
    if len(name) < 2: fail(400, "Enter your name")
    if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone(): fail(409, "This email already has an account. Log in instead.")
    salt = secrets.token_hex(16)
    cur = c.execute("INSERT INTO users(email,pw,salt,name,phone,role,city,skills,created) VALUES(?,?,?,?,?,?,?,?,?)",
        (email, hash_pw(pw, salt), salt, name, str(d.get("phone", ""))[:15], role, str(d.get("city", ""))[:40], str(d.get("skills", ""))[:200], now()))
    if role == "company":
        c.execute("UPDATE users SET api_key=? WHERE id=?", ("wh_" + secrets.token_urlsafe(24), cur.lastrowid))
    return cur.lastrowid

def login(c, email, pw):
    u = c.execute("SELECT * FROM users WHERE email=?", (str(email).strip().lower(),)).fetchone()
    ok = u and hmac.compare_digest(hash_pw(str(pw), u["salt"]), u["pw"])
    if not ok: fail(401, "Wrong email or password")
    if u["suspended"]: fail(403, "This account is paused. Contact support.")
    tok = secrets.token_urlsafe(32)
    c.execute("INSERT INTO sessions VALUES(?,?,?)", (sha(tok), u["id"], now()))
    return tok, u

def user_by_token(c, tok):
    if not tok: return None
    r = c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.th=? AND s.created>?", (sha(tok), now() - 30 * 86400)).fetchone()
    return r if r and not r["suspended"] else None

def rating(c, uid):
    r = c.execute("SELECT COUNT(*) n, AVG(stars) a FROM reviews WHERE to_id=?", (uid,)).fetchone()
    return {"count": r["n"], "avg": round(r["a"], 1) if r["n"] else None}

def on_time(c, uid, done=None):
    """Share of finished jobs delivered before the deadline. None until there are 3 finished jobs."""
    n = c.execute("SELECT COUNT(*), COALESCE(SUM(late),0) FROM jobs WHERE worker_id=? AND status='approved'", (uid,)).fetchone()
    return round(100 * (n[0] - n[1]) / n[0]) if n[0] >= 3 else None

def public_user(c, u):
    done = c.execute("SELECT COUNT(*) FROM jobs WHERE worker_id=? AND status='approved'", (u["id"],)).fetchone()[0]
    return {"id": u["id"], "name": u["name"], "role": u["role"], "city": u["city"], "skills": u["skills"], "bio": u["bio"],
            "rating": rating(c, u["id"]), "jobs_done": done, "verified": bool(u["verified"]), "on_time": on_time(c, u["id"], done)}

def me_out(c, u):
    o = public_user(c, u); o.update(email=u["email"], phone=u["phone"], is_admin=bool(u["is_admin"]), balance=balance(c, u["id"]), alerts=bool(u["alerts"]),
             has_location=u["lat"] is not None, unread=unread(c, u["id"]))
    if u["role"] == "company": o["api_key"] = u["api_key"]
    return o

# ---------- money ----------
def balance(c, uid): return c.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=?", (uid,)).fetchone()[0]
def ledger(c, uid, job, kind, amt, note=""):
    c.execute("INSERT INTO ledger(user_id,job_id,kind,amount,note,ts) VALUES(?,?,?,?,?,?)", (uid, job, kind, amt, note, now()))

def topup(c, uid, rupees, note="Added to wallet"):
    amt = to_paise(rupees)
    if amt < 10000 or amt > 5_000_000_00: fail(400, "Add between Rs 100 and Rs 50,00,000")
    ledger(c, uid, None, "topup", amt, note)

def to_paise(r):
    try: f = float(r)
    except (TypeError, ValueError): fail(400, "Enter a valid amount")
    if f != f or f in (float("inf"), float("-inf")) or f <= 0 or f > 1e9: fail(400, "Enter a valid amount")
    return int(round(f * 100))

def withdrawable(c, uid):
    """Balance minus earnings from the last PAYOUT_HOLD_HOURS (a short pause stops quick cash-out schemes)."""
    held = c.execute("SELECT COALESCE(SUM(amount),0) FROM ledger WHERE user_id=? AND kind='earn' AND ts>?", (uid, now() - PAYOUT_HOLD_HOURS * 3600)).fetchone()[0]
    return max(0, balance(c, uid) - held)

def request_payout(c, u, d):
    if u["role"] == "company": fail(403, "Company wallets can't be withdrawn here. Contact support for a refund of unused money.")
    amt = to_paise(d.get("amount")); upi = str(d.get("upi", "")).strip()
    if not UPI.match(upi): fail(400, "Enter a valid UPI ID like name@bank")
    if amt < MIN_PAYOUT: fail(400, "Minimum withdrawal is Rs 100")
    if amt > balance(c, u["id"]): fail(400, "That is more than your balance")
    if amt > withdrawable(c, u["id"]): fail(400, "Earnings from the last %d hours can be withdrawn a little later. You can withdraw up to Rs %s now." % (PAYOUT_HOLD_HOURS, rupees(withdrawable(c, u["id"]))))
    pid = c.execute("INSERT INTO payouts(user_id,amount,upi,ts) VALUES(?,?,?,?)", (u["id"], amt, upi, now())).lastrowid
    ledger(c, u["id"], None, "payout", -amt, "Withdrawal to " + upi)
    return pid

def payout_decide(c, pid, paid, webhook=False, reversal=False):
    p = c.execute("SELECT * FROM payouts WHERE id=?", (pid,)).fetchone()
    if not p: fail(404, "Not found")
    ok_states = ("requested", "processing", "paid") if reversal else ("requested", "processing") if webhook else ("requested",)
    if p["status"] not in ok_states or (not webhook and p["ref"]): fail(409, "Already handled")
    if not webhook and rzp.auto_payouts() and not p["manual"]: fail(409, "This withdrawal is being paid automatically")
    c.execute("UPDATE payouts SET status=? WHERE id=?", ("paid" if paid else "rejected", pid))
    if not paid: ledger(c, p["user_id"], None, "payout_back", p["amount"], "Withdrawal returned")
    notify(c, p["user_id"], ("Rs %s sent to %s" % (rupees(p["amount"]), p["upi"])) if paid else "Withdrawal of Rs %s was returned to your wallet" % rupees(p["amount"]), "#/wallet")

# ---------- adding money (Razorpay) ----------
def topup_start(c, u, rupees_in, order_id):
    amt = to_paise(rupees_in)
    if amt < 10000 or amt > 5_000_000_00: fail(400, "Add between Rs 100 and Rs 50,00,000")
    return amt

def topup_record(c, uid, order_id, amt): c.execute("INSERT INTO topups(order_id,user_id,amount,ts) VALUES(?,?,?,?)", (order_id, uid, amt, now()))

def topup_paid(c, order_id, payment_id, amount=None):
    """Credit a paid order exactly once, whether the browser or the webhook tells us first."""
    t = c.execute("SELECT * FROM topups WHERE order_id=?", (order_id,)).fetchone()
    if not t: return False
    if amount is not None and int(amount) != t["amount"]: return False        # amount must match what we asked for
    r = c.execute("UPDATE topups SET status='paid', payment_id=? WHERE order_id=? AND status='created'", (payment_id, order_id))
    if r.rowcount != 1: return False
    ledger(c, t["user_id"], None, "topup", t["amount"], "Added by Razorpay")
    notify(c, t["user_id"], "Rs %s added to your wallet" % rupees(t["amount"]), "#/wallet")
    return True

# ---------- jobs ----------
def job_row(c, jid):
    j = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if not j: fail(404, "Job not found")
    return j

def fee_for(pay): return pay * FEE_PCT // 100

def job_out(c, j, viewer=None, detail=False, at=None):
    comp = c.execute("SELECT id,name,city FROM users WHERE id=?", (j["company_id"],)).fetchone()
    o = {"id": j["id"], "kind": j["kind"], "title": j["title"], "city": j["city"], "pay": j["pay"], "status": j["status"],
         "skills": j["skills"], "expires_at": j["expires_at"], "due_at": j["due_at"], "due_hours": j["due_hours"],
         "company": {"id": comp["id"], "name": comp["name"], "city": comp["city"], "rating": rating(c, comp["id"])},
         "you_get": j["pay"] - fee_for(j["pay"]), "fee_pct": FEE_PCT, "created": j["created"],
         "category": j["category"], "qty": j["qty"], "need_id": j["kind"] == "field" and j["pay"] >= ID_REQUIRED_ABOVE}
    if at and j["lat"] is not None:
        d = km(at[0], at[1], j["lat"], j["lng"]); o["distance_km"] = round(d, 1); o["far"] = d > NEAR_KM
    if detail:
        o["descr"] = j["descr"]
    mine = viewer and (viewer["id"] == j["company_id"] or viewer["id"] == j["worker_id"] or viewer["is_admin"])
    if mine:
        o["can_rate"] = j["status"] == "approved" and viewer["id"] in (j["company_id"], j["worker_id"]) and not c.execute("SELECT 1 FROM reviews WHERE job_id=? AND from_id=?", (j["id"], viewer["id"])).fetchone()
        o.update(descr=j["descr"], note=j["note"], link=j["link"], has_photo=bool(j["photo"]), reject_reason=j["reject_reason"],
                 revisions=j["revisions"], pay_final=j["pay_final"], submitted_at=j["submitted_at"], ref=j["ref"], worker_id=j["worker_id"])
        if j["worker_id"]:
            w = c.execute("SELECT * FROM users WHERE id=?", (j["worker_id"],)).fetchone()
            o["worker"] = public_user(c, w)
            if viewer["id"] == j["company_id"] or viewer["is_admin"]: o["worker"]["phone"] = w["phone"]
        if viewer["id"] == j["company_id"]: o["company"]["phone"] = None
        if viewer["id"] == j["worker_id"] and j["lat"] is not None and j["status"] in ("assigned", "submitted"): o["spot"] = {"lat": j["lat"], "lng": j["lng"]}
        if viewer["id"] == j["worker_id"]:
            cu = c.execute("SELECT phone FROM users WHERE id=?", (j["company_id"],)).fetchone()
            o["company"]["phone"] = cu["phone"]
    if viewer and viewer["role"] == "developer" and j["kind"] == "tech":
        a = c.execute("SELECT * FROM apps WHERE job_id=? AND dev_id=?", (j["id"], viewer["id"])).fetchone()
        if a: o["my_application"] = {"price": a["price"], "msg": a["msg"], "status": a["status"]}
    return o

def post_job(c, u, d, ref=None, webhook=None):
    if u["role"] != "company": fail(403, "Only companies can post work")
    kind = d.get("kind")
    if kind not in ("field", "tech"): fail(400, "Choose field work or tech project")
    title = str(d.get("title", "")).strip()[:100]; descr = str(d.get("descr", "")).strip()[:3000]
    if len(title) < 4: fail(400, "Give the job a clear title")
    if len(descr) < 10: fail(400, "Explain what has to be done")
    pay = to_paise(d.get("pay"))
    if pay < 5000 or pay > 5_000_000_00: fail(400, "Pay must be between Rs 50 and Rs 50,00,000")
    try: days = max(1, min(60, int(d.get("open_days", 7)))); hours = max(1, min(24 * 90, int(d.get("due_hours", 48 if kind == "field" else 24 * 14))))
    except (TypeError, ValueError): fail(400, "Check the days and hours")
    if webhook is not None:
        if not safe_url(webhook): fail(400, "webhook_url must be a public https address")
    if balance(c, u["id"]) < pay: fail(402, "Add money to your wallet first. The pay is held safely until the work is approved.")
    cat = d.get("category") or None
    if cat and (cat not in CATS or CATS[cat]["kind"] != kind): fail(400, "Pick a job type that matches")
    try: qty = float(d["qty"]) if d.get("qty") not in (None, "") else None
    except (TypeError, ValueError): fail(400, "Check the quantity")
    if qty is not None and not (0 < qty < 100000): fail(400, "Check the quantity")
    lat = lng = None
    try:
        if d.get("lat") not in (None, "") and d.get("lng") not in (None, ""):
            lat, lng = round(float(d["lat"]), 3), round(float(d["lng"]), 3)
            if not (6 <= lat <= 38 and 68 <= lng <= 98): lat = lng = None   # outside India: ignore
    except (TypeError, ValueError): lat = lng = None
    if lat is None:
        xy = city_xy(d.get("city"))
        if xy: lat, lng = xy
    jid = c.execute("INSERT INTO jobs(company_id,kind,title,descr,city,pay,status,expires_at,due_hours,created,webhook,ref,skills,category,qty,lat,lng) VALUES(?,?,?,?,?,?,'open',?,?,?,?,?,?,?,?,?,?)",
        (u["id"], kind, title, descr, str(d.get("city", ""))[:40], pay, now() + days * 86400, hours, now(), webhook, (str(ref)[:60] if ref else None), str(d.get("skills", ""))[:120], cat, qty, lat, lng)).lastrowid
    ledger(c, u["id"], jid, "hold", -pay, "Held for: " + title)
    alert_new_job(c, jid)
    return jid

def claim(c, u, jid):
    j = job_row(c, jid)
    if u["role"] != "worker": fail(403, "Only workers can take field jobs")
    if j["kind"] != "field": fail(400, "This is a tech project. Developers apply with a proposal.")
    if j["pay"] >= ID_REQUIRED_ABOVE and not u["verified"]:
        fail(403, "Verify your ID first (about 2 minutes). Companies hand over goods, so we check who is coming.")
    if c.execute("SELECT COUNT(*) FROM jobs WHERE worker_id=? AND status IN ('assigned','submitted')", (u["id"],)).fetchone()[0] >= MAX_ACTIVE:
        fail(409, "Finish one of your current jobs first (limit %d at a time)" % MAX_ACTIVE)
    r = c.execute("UPDATE jobs SET status='assigned', worker_id=?, assigned_at=?, due_at=?+due_hours*3600, pay_final=pay WHERE id=? AND status='open' AND expires_at>?",
                  (u["id"], now(), now(), jid, now()))
    if r.rowcount != 1: fail(409, "Someone else just took this job")
    notify(c, j["company_id"], "%s took your job: %s" % (u["name"], j["title"]), "#/job/%d" % jid)

def apply(c, u, jid, d):
    j = job_row(c, jid)
    if u["role"] != "developer": fail(403, "Only developers can apply to tech projects")
    if j["kind"] != "tech" or j["status"] != "open" or j["expires_at"] < now(): fail(409, "This project is not open")
    price = to_paise(d.get("price")); msg = str(d.get("msg", "")).strip()[:1000]
    if price > j["pay"]: fail(400, "Your price is above the budget of Rs %d" % (j["pay"] // 100))
    if price < 5000: fail(400, "Minimum price is Rs 50")
    if len(msg) < 10: fail(400, "Tell the company why you are the right person")
    try: c.execute("INSERT INTO apps(job_id,dev_id,msg,price,created) VALUES(?,?,?,?,?)", (jid, u["id"], msg, price, now()))
    except sqlite3.IntegrityError: fail(409, "You already applied")
    notify(c, j["company_id"], "%s applied (Rs %d) to: %s" % (u["name"], price // 100, j["title"]), "#/job/%d" % jid)

def applications(c, u, jid):
    j = job_row(c, jid)
    if j["company_id"] != u["id"] and not u["is_admin"]: fail(403, "Not your project")
    out = []
    for a in c.execute("SELECT * FROM apps WHERE job_id=? ORDER BY created", (jid,)):
        d = c.execute("SELECT * FROM users WHERE id=?", (a["dev_id"],)).fetchone()
        out.append({"id": a["id"], "price": a["price"], "msg": a["msg"], "status": a["status"], "dev": public_user(c, d)})
    return out

def hire(c, u, jid, app_id):
    j = job_row(c, jid)
    if j["company_id"] != u["id"]: fail(403, "Not your project")
    a = c.execute("SELECT * FROM apps WHERE id=? AND job_id=?", (app_id, jid)).fetchone()
    if not a or a["status"] != "pending": fail(404, "Application not found")
    r = c.execute("UPDATE jobs SET status='assigned', worker_id=?, assigned_at=?, due_at=?+due_hours*3600, pay_final=? WHERE id=? AND status='open'", (a["dev_id"], now(), now(), a["price"], jid))
    if r.rowcount != 1: fail(409, "This project is no longer open")
    c.execute("UPDATE apps SET status=CASE WHEN id=? THEN 'hired' ELSE 'declined' END WHERE job_id=?", (app_id, jid))
    if j["pay"] > a["price"]: ledger(c, u["id"], jid, "release", j["pay"] - a["price"], "Budget not used: " + j["title"])
    notify(c, a["dev_id"], "You are hired for: %s (Rs %d)" % (j["title"], a["price"] // 100), "#/job/%d" % jid)

def submit(c, u, jid, d):
    j = job_row(c, jid)
    if j["worker_id"] != u["id"] or j["status"] != "assigned": fail(409, "You cannot submit this job right now")
    note = str(d.get("note", "")).strip()[:2000]; link = str(d.get("link", "")).strip()[:500]; photo = decode_img(d.get("photo"))
    if link and not re.match(r"^https?://", link): fail(400, "Link must start with http:// or https://")
    if len(note) < 5: fail(400, "Write a short note about what you did")
    if j["kind"] == "field" and not photo: fail(400, "Add a photo as proof of the work")
    if j["kind"] == "tech" and not link: fail(400, "Add a link to your work (repository, drive or demo)")
    c.execute("UPDATE jobs SET status='submitted', submitted_at=?, note=?, link=?, photo=COALESCE(?,photo), reject_reason=NULL, late=CASE WHEN late=1 OR (due_at IS NOT NULL AND ?>due_at) THEN 1 ELSE 0 END WHERE id=?", (now(), note, link, photo, now(), jid))
    purge_track(c, jid)
    notify(c, j["company_id"], "Proof sent. Please approve: " + j["title"], "#/job/%d" % jid)

def purge_track(c, jid): c.execute("DELETE FROM track WHERE job_id=?", (jid,))   # location is kept only while the job is in progress

def pay_worker(c, j, auto=False):
    purge_track(c, j["id"])
    p = j["pay_final"]; fee = fee_for(p)
    ledger(c, j["worker_id"], j["id"], "earn", p - fee, "Paid: " + j["title"])
    if fee: ledger(c, PLATFORM, j["id"], "fee", fee, "Fee: " + j["title"])
    c.execute("UPDATE jobs SET status='approved', done_at=? WHERE id=?", (now(), j["id"]))
    notify(c, j["worker_id"], "You're paid Rs %s for: %s" % (rupees(p - fee), j["title"]), "#/wallet")
    if auto: notify(c, j["company_id"], "Auto-approved after 3 days: " + j["title"], "#/job/%d" % j["id"])
    if j["webhook"]: queue_hook(c, j["webhook"], {"event": "job.approved", "job_id": j["id"], "ref": j["ref"], "auto": auto})

def review(c, j, from_id, to_id, d, strict=False):
    try: stars = int(d.get("stars") or 0)
    except (TypeError, ValueError): stars = 0
    if not 1 <= stars <= 5:
        if strict: fail(400, "Choose 1 to 5 stars")
        return
    if c.execute("SELECT 1 FROM reviews WHERE job_id=? AND from_id=?", (j["id"], from_id)).fetchone():
        if strict: fail(409, "You already rated this job")
        return
    c.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?)", (j["id"], from_id, to_id, stars, str(d.get("text", "")).strip()[:300], now()))

def rate_job(c, u, jid, d):
    j = job_row(c, jid)
    if j["status"] != "approved": fail(409, "You can rate once the job is finished")
    if u["id"] == j["company_id"]: to = j["worker_id"]
    elif u["id"] == j["worker_id"]: to = j["company_id"]
    else: fail(403, "Not your job")
    review(c, j, u["id"], to, d, strict=True)
    notify(c, to, "%s rated you %s★ for: %s" % (u["name"], int(d["stars"]), j["title"]), "#/u/%d" % to, wa=False)

def profile_out(c, uid):
    u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not u or u["suspended"]: fail(404, "Person not found")
    o = public_user(c, u); o["member_since"] = time.strftime("%Y", time.gmtime(u["created"]))
    o["reviews"] = [dict(r) for r in c.execute("SELECT r.stars, r.text, r.ts, f.name AS by, j.title FROM reviews r JOIN users f ON f.id=r.from_id JOIN jobs j ON j.id=r.job_id WHERE r.to_id=? ORDER BY r.ts DESC LIMIT 20", (uid,))]
    return o

def approve(c, u, jid, d):
    j = job_row(c, jid)
    if j["company_id"] != u["id"]: fail(403, "Not your job")
    if j["status"] != "submitted": fail(409, "Nothing to approve")
    pay_worker(c, j); review(c, j, u["id"], j["worker_id"], d)

def reject(c, u, jid, d):
    j = job_row(c, jid)
    if j["company_id"] != u["id"]: fail(403, "Not your job")
    if j["status"] != "submitted": fail(409, "Nothing to reject")
    why = str(d.get("reason", "")).strip()[:500]
    if len(why) < 5: fail(400, "Tell the worker what to fix")
    rev = j["revisions"] + 1
    if rev > MAX_REVISIONS:
        c.execute("UPDATE jobs SET status='disputed', reject_reason=?, revisions=? WHERE id=?", (why, rev, jid))
    else:
        c.execute("UPDATE jobs SET status='assigned', reject_reason=?, revisions=?, due_at=?+24*3600 WHERE id=?", (why, rev, now(), jid))
    notify(c, j["worker_id"], ("Fix needed: " if rev <= MAX_REVISIONS else "Sent to support: ") + j["title"], "#/job/%d" % jid)

def cancel(c, u, jid):
    j = job_row(c, jid)
    if j["company_id"] != u["id"]: fail(403, "Not your job")
    if j["status"] != "open": fail(409, "Only jobs nobody has taken can be cancelled")
    c.execute("UPDATE jobs SET status='cancelled' WHERE id=?", (jid,))
    ledger(c, u["id"], jid, "release", j["pay"], "Cancelled: " + j["title"])

def abandon(c, u, jid):
    j = job_row(c, jid)
    if j["worker_id"] != u["id"] or j["status"] != "assigned": fail(409, "Not possible now")
    reopen(c, j, strike=False)

def reopen(c, j, strike):
    purge_track(c, j["id"])
    c.execute("UPDATE jobs SET status='open', worker_id=NULL, assigned_at=NULL, due_at=NULL, pay_final=NULL, expires_at=MAX(expires_at,?) WHERE id=?", (now() + 2 * 86400, j["id"]))
    c.execute("UPDATE apps SET status='dropped' WHERE job_id=? AND status='hired'", (j["id"],))
    if j["pay_final"] and j["pay_final"] < j["pay"]: c.execute("UPDATE jobs SET pay=? WHERE id=?", (j["pay_final"], j["id"]))   # budget is now what is still held; never take more from the wallet
    if strike and j["worker_id"]:
        c.execute("UPDATE users SET strikes=strikes+1 WHERE id=?", (j["worker_id"],))
        notify(c, j["worker_id"], "You missed the deadline, so the job went back to others: " + j["title"], "#/my")
    if j["worker_id"] and j["company_id"]: notify(c, j["company_id"], "Job is open again (worker did not finish): " + j["title"], "#/job/%d" % j["id"])

def resolve(c, jid, pay_worker_flag):
    j = job_row(c, jid)
    if j["status"] != "disputed": fail(409, "Not in dispute")
    if pay_worker_flag: pay_worker(c, j)
    else:
        notify(c, j["worker_id"], "Support refunded the company for: " + j["title"], "#/job/%d" % jid)
        ledger(c, j["company_id"], jid, "release", j["pay_final"], "Refund: " + j["title"])
        c.execute("UPDATE jobs SET status='refunded', done_at=? WHERE id=?", (now(), jid))

def tick(c=None):
    """Housekeeping: expire old jobs, pay when company is silent, free up jobs the worker dropped."""
    own = c is None
    if own: c = db(); c.execute("BEGIN IMMEDIATE")
    t = now()
    for j in c.execute("SELECT * FROM jobs WHERE status='open' AND expires_at<?", (t,)).fetchall():
        c.execute("UPDATE jobs SET status='expired' WHERE id=?", (j["id"],))
        ledger(c, j["company_id"], j["id"], "release", j["pay"], "Nobody took it: " + j["title"])
        notify(c, j["company_id"], "Nobody took your job, money returned: " + j["title"], "#/wallet")
    for j in c.execute("SELECT * FROM jobs WHERE status='submitted' AND submitted_at<?", (t - AUTO_APPROVE_HOURS * 3600,)).fetchall():
        pay_worker(c, j, auto=True)
    c.execute("DELETE FROM track WHERE job_id NOT IN (SELECT id FROM jobs WHERE status='assigned')")
    for j in c.execute("SELECT * FROM jobs WHERE status='assigned' AND due_at<?", (t - GRACE_HOURS * 3600,)).fetchall():
        reopen(c, j, strike=True)
    c.execute("DELETE FROM sessions WHERE created<?", (t - 30 * 86400,))
    if own: c.execute("COMMIT"); c.close()

# ---------- webhooks (so RiceHub or any system can be told when a job is done) ----------
def safe_url(u):
    try:
        p = urlparse(u)
        if p.scheme != "https" or not p.hostname: return False
        for info in socket.getaddrinfo(p.hostname, p.port or 443):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved: return False
        return True
    except Exception:
        return False

def queue_hook(c, url, body): c.execute("INSERT INTO hooks(url,body,next_at) VALUES(?,?,?)", (url, json.dumps(body), now()))

def send_hooks(allow_any=False):
    with db() as c: rows = c.execute("SELECT * FROM hooks WHERE done=0 AND next_at<=? LIMIT 20", (now(),)).fetchall()
    res = []
    for h in rows:
        ok = False
        try:
            if allow_any or safe_url(h["url"]):
                req = urllib.request.Request(h["url"], h["body"].encode(), {"Content-Type": "application/json"})
                ok = 200 <= urllib.request.urlopen(req, timeout=8).status < 300
        except Exception: ok = False
        res.append((h, ok))
    if res:
        with tx() as c:
            for h, ok in res:
                tries = h["tries"] + 1
                c.execute("UPDATE hooks SET tries=?, done=?, next_at=? WHERE id=?", (tries, 1 if ok or tries >= 6 else 0, now() + 60 * 3 ** tries, h["id"]))

def ledger_out(c, uid, n=50):
    return [dict(r) for r in c.execute("SELECT id,job_id,kind,amount,note,ts FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, n))]

# ---------- helpers ----------
import math
def rupees(p): return ("%d" % (p // 100)) if p % 100 == 0 else "%.2f" % (p / 100)

def km(lat1, lng1, lat2, lng2):
    p = math.pi / 180; a = math.sin((lat2 - lat1) * p / 2) ** 2 + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lng2 - lng1) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(a))

def decode_img(data, limit=None):
    if not data: return None
    try: b = base64.b64decode(str(data).split(",")[-1], validate=True)
    except Exception: fail(400, "Photo could not be read")
    if len(b) > (limit or MAX_PHOTO): fail(413, "Photo is too large")
    if not (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n" or (b[:4] == b"RIFF" and b[8:12] == b"WEBP")): fail(400, "Photo must be JPG, PNG or WebP")
    return b

# ---------- alerts: in the app always, WhatsApp/SMS through your sender ----------
def norm_phone(p):
    d = re.sub(r"\D", "", p or "")
    if len(d) == 10 and d[0] in "6789": return "+91" + d
    if len(d) == 12 and d.startswith("91") and d[2] in "6789": return "+" + d
    return None

def notify(c, uid, text, link=None, wa=True, kind="info"):
    if not uid: return
    u = c.execute("SELECT phone, alerts FROM users WHERE id=?", (uid,)).fetchone()
    if not u: return
    c.execute("INSERT INTO notes(user_id,text,link,ts) VALUES(?,?,?,?)", (uid, text[:300], link, now()))
    if c.execute("SELECT 1 FROM push_subs WHERE user_id=? LIMIT 1", (uid,)).fetchone(): c.execute("INSERT INTO push_queue(user_id,created_at) SELECT ?,? WHERE NOT EXISTS (SELECT 1 FROM push_queue WHERE user_id=?)", (uid, now(), uid))   # one ping covers several news items
    if wa and u["alerts"]:
        ph = norm_phone(u["phone"])
        if ph: c.execute("INSERT INTO outbox(user_id,to_phone,text,kind,ts) VALUES(?,?,?,?,?)", (uid, ph, "WorkHub: " + text[:300], kind, now()))

def unread(c, uid): return c.execute("SELECT COUNT(*) FROM notes WHERE user_id=? AND read=0", (uid,)).fetchone()[0]
def notes_out(c, uid):
    rows = [dict(r) for r in c.execute("SELECT id,text,link,read,ts FROM notes WHERE user_id=? ORDER BY id DESC LIMIT 40", (uid,))]
    c.execute("UPDATE notes SET read=1 WHERE user_id=?", (uid,)); return rows

def alert_new_job(c, jid, limit=50, daily_cap=5):
    """Tell the right people about a new job: workers within 25 km (or same city), developers whose skills match."""
    j = job_row(c, jid); field = j["kind"] == "field"
    want = set(w for w in re.split(r"[,\s]+", (j["skills"] or "").lower()) if len(w) > 1)
    sent = 0
    for u in c.execute("SELECT * FROM users WHERE role=? AND suspended=0 AND alerts=1 ORDER BY id DESC LIMIT 3000", ("worker" if field else "developer",)):
        if sent >= limit: break
        if field:
            xy = (u["lat"], u["lng"]) if u["lat"] is not None else city_xy(u["city"])
            near = (xy and j["lat"] is not None and km(xy[0], xy[1], j["lat"], j["lng"]) <= 25) or (not xy and (u["city"] or "").lower() == (j["city"] or "").lower() and u["city"])
            if not near: continue
            if j["pay"] >= ID_REQUIRED_ABOVE and not u["verified"]: txt = "New job near you: %s, Rs %s. Verify your ID to take it." % (j["title"], rupees(j["pay"]))
            else: txt = "New job near you: %s, Rs %s" % (j["title"], rupees(j["pay"]))
        else:
            have = set(w for w in re.split(r"[,\s]+", (u["skills"] or "").lower()) if len(w) > 1)
            if want and not (want & have): continue
            txt = "New project: %s, budget Rs %s" % (j["title"], rupees(j["pay"]))
        today = c.execute("SELECT COUNT(*) FROM outbox WHERE user_id=? AND kind='newjob' AND ts>?", (u["id"], now() - 86400)).fetchone()[0]
        notify(c, u["id"], txt, "#/job/%d" % jid, wa=today < daily_cap, kind="newjob"); sent += 1

def send_outbox():
    """Send queued WhatsApp/SMS. Needs WORKHUB_MSG_WEBHOOK (an https URL of your sender); otherwise they are only logged.
    The slow network calls happen outside the database lock."""
    with db() as c: rows = c.execute("SELECT * FROM outbox WHERE status='new' ORDER BY id LIMIT 20").fetchall()
    res = []
    for m in rows:
        ok = None
        if MSG_WEBHOOK:
            try:
                req = urllib.request.Request(MSG_WEBHOOK, json.dumps({"to": m["to_phone"], "text": m["text"]}).encode(), {"Content-Type": "application/json"})
                ok = 200 <= urllib.request.urlopen(req, timeout=8).status < 300
            except Exception: ok = False
        else: print("[message to %s] %s" % (m["to_phone"], m["text"]))
        res.append((m, ok))
    if res:
        with tx() as c:
            for m, ok in res:
                tries = m["tries"] + 1
                st = "logged" if ok is None else "sent" if ok else ("failed" if tries >= 4 else "new")
                c.execute("UPDATE outbox SET tries=?, status=? WHERE id=?", (tries, st, m["id"]))

# ---------- price guide ----------
# STARTING ESTIMATES (paise). They are guesses until real jobs finish; the guide then shows what jobs actually paid.
CATS = {
 "delivery": dict(kind="field", label="Delivery", unit="km", base=12000, per=1500),
 "loading":  dict(kind="field", label="Loading / unloading", unit="bags", base=20000, per=500),
 "packing":  dict(kind="field", label="Packing", unit="bags", base=20000, per=400),
 "helper":   dict(kind="field", label="Helper / errand", unit="hours", base=0, per=15000),
 "website":  dict(kind="tech", label="Website", lo=500000, hi=3000000),
 "app":      dict(kind="tech", label="Mobile app", lo=2000000, hi=10000000),
 "fix":      dict(kind="tech", label="Bug fix / small change", lo=100000, hi=500000),
 "data":     dict(kind="tech", label="Data / sheet / automation", lo=100000, hi=800000),
 "other_tech": dict(kind="tech", label="Other tech work", lo=100000, hi=2000000),
}
def round10(p): return int(round(p / 1000.0)) * 1000   # nearest Rs 10

def guide(c, category, qty=None, city=None):
    g = CATS.get(category)
    if not g: fail(400, "Unknown job type")
    if g["kind"] == "field":
        q = max(1.0, float(qty or 1)); fair = g["base"] + g["per"] * q
        out = {"low": max(5000, round10(fair * 0.85)), "high": round10(fair * 1.35), "fair": round10(fair), "unit": g["unit"], "basis": "estimate"}
    else:
        out = {"low": g["lo"], "high": g["hi"], "fair": (g["lo"] + g["hi"]) // 2, "unit": None, "basis": "estimate"}
    out["label"] = g["label"]; out["kind"] = g["kind"]
    rows = [r[0] for r in c.execute("SELECT pay_final FROM jobs WHERE category=? AND status='approved' AND pay_final IS NOT NULL" + (" AND LOWER(city)=?" if city else "") + " ORDER BY pay_final", ((category, city.lower()) if city else (category,)))]
    if len(rows) < 5 and city:
        rows = [r[0] for r in c.execute("SELECT pay_final FROM jobs WHERE category=? AND status='approved' AND pay_final IS NOT NULL ORDER BY pay_final", (category,))]
    if len(rows) >= 5: out["recent"] = {"n": len(rows), "median": rows[len(rows) // 2]}
    return out

# ---------- ID check ----------
ID_TYPES = ("aadhaar", "pan", "voter", "driving")
def submit_kyc(c, u, d):
    if u["role"] == "company": fail(403, "ID check is for workers and developers")
    cur = c.execute("SELECT status FROM kyc WHERE user_id=?", (u["id"],)).fetchone()
    if cur and cur["status"] in ("approved", "pending"): fail(409, "Your ID is already " + ("verified" if cur["status"] == "approved" else "being checked"))
    t = d.get("id_type"); last4 = str(d.get("last4", "")).strip().upper()
    if t not in ID_TYPES: fail(400, "Choose an ID type")
    if not re.match(r"^[A-Z0-9]{4}$", last4): fail(400, "Enter only the last 4 characters of your ID number")
    idp = decode_img(d.get("id_photo"), 1_200_000); sf = decode_img(d.get("selfie"), 1_200_000)
    if not idp or not sf: fail(400, "Add a photo of your ID and a selfie")
    c.execute("INSERT OR REPLACE INTO kyc(user_id,id_type,last4,id_photo,selfie,status,ts) VALUES(?,?,?,?,?,'pending',?)", (u["id"], t, last4, idp, sf, now()))

def kyc_status(c, uid):
    r = c.execute("SELECT id_type,last4,status,reason,ts FROM kyc WHERE user_id=?", (uid,)).fetchone()
    return dict(r) if r else {"status": "none"}

def kyc_decide(c, uid, ok, reason=""):
    r = c.execute("SELECT status FROM kyc WHERE user_id=?", (uid,)).fetchone()
    if not r or r["status"] != "pending": fail(409, "Nothing to decide")
    reason = str(reason).strip()[:200]
    if not ok and len(reason) < 3: fail(400, "Tell the person what to fix")
    c.execute("UPDATE kyc SET status=?, reason=? WHERE user_id=?", ("approved" if ok else "rejected", None if ok else reason, uid))
    c.execute("UPDATE users SET verified=? WHERE id=?", (1 if ok else 0, uid))
    notify(c, uid, "Your ID is verified. You can take jobs." if ok else "ID not accepted: " + reason + ". Please send it again.", "#/verify")

def can_see_selfie(c, viewer, uid):
    if viewer["is_admin"]: return True
    return bool(c.execute("SELECT 1 FROM jobs WHERE company_id=? AND worker_id=? AND status IN ('assigned','submitted','disputed')", (viewer["id"], uid)).fetchone())

# ---------- chat between a company and the person on a job ----------
def chat_peer(c, u, j, with_id):
    """The thread is always (job, non-company person). Returns that person's id."""
    if u["role"] == "company":
        if j["company_id"] != u["id"]: fail(403, "Not your job")
        try: peer = int(with_id)
        except (TypeError, ValueError): fail(400, "Choose who to message")
        ok = peer == j["worker_id"] or c.execute("SELECT 1 FROM apps WHERE job_id=? AND dev_id=?", (j["id"], peer)).fetchone() or \
             c.execute("SELECT 1 FROM messages WHERE job_id=? AND peer_id=?", (j["id"], peer)).fetchone()
        if not ok: fail(403, "No conversation with this person")
        return peer
    if u["role"] != ("worker" if j["kind"] == "field" else "developer"): fail(403, "Not for you")
    if j["status"] != "open" and j["worker_id"] != u["id"] and not c.execute("SELECT 1 FROM messages WHERE job_id=? AND peer_id=?", (j["id"], u["id"])).fetchone(): fail(403, "This job is taken")
    return u["id"]

def chat_get(c, u, jid, with_id=None):
    j = job_row(c, jid); peer = chat_peer(c, u, j, with_id)
    c.execute("UPDATE messages SET read=1 WHERE job_id=? AND peer_id=? AND from_id!=?", (jid, peer, u["id"]))
    rows = [dict(r) for r in c.execute("SELECT id,from_id,body,ts FROM messages WHERE job_id=? AND peer_id=? ORDER BY id DESC LIMIT 100", (jid, peer))][::-1]
    return {"peer_id": peer, "messages": rows}

def chat_send(c, u, jid, d):
    j = job_row(c, jid); peer = chat_peer(c, u, j, d.get("with"))
    body = str(d.get("body", "")).strip()[:500]
    if not body: fail(400, "Write a message")
    if c.execute("SELECT COUNT(*) FROM messages WHERE from_id=? AND ts>?", (u["id"], now() - 60)).fetchone()[0] >= 15: fail(429, "Slow down a little")
    to = peer if u["id"] != peer else j["company_id"]
    waiting = c.execute("SELECT 1 FROM messages WHERE job_id=? AND peer_id=? AND from_id=? AND read=0", (jid, peer, u["id"])).fetchone()
    c.execute("INSERT INTO messages(job_id,peer_id,from_id,body,ts) VALUES(?,?,?,?,?)", (jid, peer, u["id"], body, now()))
    notify(c, to, "Message from %s about %s: %s" % (u["name"], j["title"], body[:80]), "#/job/%d" % jid, wa=not waiting, kind="chat")

def chat_threads(c, u, jid):
    j = job_row(c, jid)
    if j["company_id"] != u["id"]: fail(403, "Not your job")
    ids = [r[0] for r in c.execute("SELECT DISTINCT peer_id FROM messages WHERE job_id=?", (jid,))]
    if j["worker_id"] and j["worker_id"] not in ids: ids.append(j["worker_id"])
    out = []
    for pid in ids:
        n = c.execute("SELECT name FROM users WHERE id=?", (pid,)).fetchone()
        un = c.execute("SELECT COUNT(*) FROM messages WHERE job_id=? AND peer_id=? AND from_id=? AND read=0", (jid, pid, pid)).fetchone()[0]
        out.append({"id": pid, "name": n["name"] if n else "?", "unread": un, "assigned": pid == j["worker_id"]})
    return out

def process_payouts():
    """Pay waiting withdrawals through RazorpayX. Network calls happen outside the database lock; the idempotency key makes retries safe."""
    if not rzp.auto_payouts(): return
    with db() as c: rows = c.execute("SELECT p.*, u.name, u.email, u.phone FROM payouts p JOIN users u ON u.id=p.user_id WHERE p.status='requested' AND p.manual=0 AND p.ref IS NULL ORDER BY p.id LIMIT 10").fetchall()
    for p in rows:
        with db() as c: cache = c.execute("SELECT * FROM rzp_fund WHERE user_id=?", (p["user_id"],)).fetchone()
        try:
            fa, contact = rzp.fund_account(p["user_id"], p["name"], p["email"], norm_phone(p["phone"]) or "", p["upi"], cache)
            if not cache or cache["upi"] != p["upi"]:
                with tx() as c: c.execute("INSERT OR REPLACE INTO rzp_fund VALUES(?,?,?,?)", (p["user_id"], contact, fa, p["upi"]))
            res = rzp.create_payout(p["id"], fa, p["amount"])
            with tx() as c: c.execute("UPDATE payouts SET ref=?, status='processing' WHERE id=? AND status='requested'", (res.get("id"), p["id"]))
        except rzp.RzpError as e:
            with tx() as c:
                tries = p["tries"] + 1
                c.execute("UPDATE payouts SET tries=?, manual=? WHERE id=?", (tries, 1 if (e.status != 0 and tries >= 3) or tries >= 10 else 0, p["id"]))

# ---------- live location while a job is in progress ----------
AVG_KMH = 25     # rough speed used for the "about N min" estimate

def track_post(c, u, jid, d):
    j = job_row(c, jid)
    if j["worker_id"] != u["id"] or j["status"] != "assigned" or j["kind"] != "field": fail(409, "Location is shared only while you are on a field job")
    try:
        lat, lng = float(d.get("lat")), float(d.get("lng")); acc = float(d.get("acc") or 0)
    except (TypeError, ValueError): fail(400, "Bad location")
    if not (6 <= lat <= 38 and 68 <= lng <= 98): fail(400, "Location is outside India")
    last = c.execute("SELECT ts FROM track WHERE job_id=? ORDER BY id DESC LIMIT 1", (jid,)).fetchone()
    if last and now() - last["ts"] < 5: return                                  # ignore floods
    c.execute("INSERT INTO track(job_id,lat,lng,acc,ts) VALUES(?,?,?,?,?)", (jid, round(lat, 5), round(lng, 5), min(acc, 5000), now()))
    c.execute("DELETE FROM track WHERE job_id=? AND id NOT IN (SELECT id FROM track WHERE job_id=? ORDER BY id DESC LIMIT 40)", (jid, jid))

def track_get(c, u, jid):
    j = job_row(c, jid)
    if u["id"] not in (j["company_id"], j["worker_id"]) and not u["is_admin"]: fail(403, "Not allowed")
    if j["status"] != "assigned": return {"sharing": False}
    rows = c.execute("SELECT lat,lng,acc,ts FROM track WHERE job_id=? ORDER BY id DESC LIMIT 40", (jid,)).fetchall()[::-1]
    if not rows: return {"sharing": False}
    last = rows[-1]; o = {"sharing": now() - last["ts"] < 600, "lat": last["lat"], "lng": last["lng"], "acc": last["acc"], "age_s": now() - last["ts"], "trail": [[r["lat"], r["lng"]] for r in rows]}
    if j["lat"] is not None:
        d = km(last["lat"], last["lng"], j["lat"], j["lng"]); o["to_spot_km"] = round(d, 1); o["eta_min"] = max(1, round(d / AVG_KMH * 60)); o["spot"] = {"lat": j["lat"], "lng": j["lng"]}
    return o
