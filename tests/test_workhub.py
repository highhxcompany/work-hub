import os, sys, json, tempfile, threading, unittest, base64, urllib.request, urllib.error, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["WORKHUB_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["WORKHUB_DEV_TOPUP"] = "1"; os.environ["WORKHUB_RATE"] = "100000"; os.environ["WORKHUB_PAYOUT_HOLD_HOURS"] = "0"
import core, server
from http.server import ThreadingHTTPServer
core.init()
srv = ThreadingHTTPServer(("127.0.0.1", 0), server.H); PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
JPG = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 100).decode()

class Client:
    def __init__(self): self.cookie = None
    def call(self, method, path, body=None, headers=None):
        h = {"Content-Type": "application/json", "X-Requested-With": "workhub", **(headers or {})}
        if self.cookie: h["Cookie"] = self.cookie
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), json.dumps(body).encode() if body is not None else None, h, method=method)
        try: resp = urllib.request.urlopen(r)
        except urllib.error.HTTPError as e: resp = e
        raw = resp.read()
        sc = resp.headers.get("Set-Cookie")
        if sc and "=;" not in sc: self.cookie = sc.split(";")[0]
        try: return resp.status, json.loads(raw)
        except ValueError: return resp.status, raw

n = [0]
def person(role, verified=True, **kw):
    n[0] += 1; c = Client()
    s, d = c.call("POST", "/api/signup", dict(email="u%d@x.com" % n[0], password="password1", role=role, name="User %d" % n[0], city="Pune", phone="9999999999", **kw))
    assert s == 201, d
    c.id = d["id"]
    if verified and role == "worker":
        with core.tx() as db_: db_.execute("UPDATE users SET verified=1 WHERE id=?", (c.id,))
    return c

def balance(c): return c.call("GET", "/api/wallet")[1]["balance"]
def funded_company(rs=20000):
    co = person("company"); r = co.call("POST", "/api/wallet/topup", {"amount": rs}); assert r[0] == 200, r; return co
def field_job(co, pay=500, **kw):
    s, d = co.call("POST", "/api/jobs", {**dict(kind="field", title="Deliver bags", descr="Take bags to the shop", pay=pay, city="Pune"), **kw}); assert s == 201, d; return d["id"]

class TestFlow(unittest.TestCase):
    def test_field_job_full_cycle_and_fee(self):
        co, w = funded_company(), person("worker")
        with core.db() as c: fee0 = core.balance(c, core.PLATFORM)
        j = field_job(co, 500)
        self.assertEqual(balance(co), 19500 * 100)                        # pay held
        self.assertEqual(w.call("POST", "/api/jobs/%d/claim" % j)[0], 200)
        self.assertEqual(w.call("POST", "/api/jobs/%d/submit" % j, {"note": "done"})[0], 400)   # photo needed
        self.assertEqual(w.call("POST", "/api/jobs/%d/submit" % j, {"note": "delivered ok", "photo": JPG})[0], 200)
        self.assertEqual(co.call("GET", "/api/jobs/%d/photo" % j)[0], 200)
        self.assertEqual(co.call("POST", "/api/jobs/%d/approve" % j, {"stars": 5})[0], 200)
        self.assertEqual(balance(w), 45000)                              # 500 - 10%
        self.assertEqual(balance(co), 19500 * 100)
        with core.db() as c: self.assertEqual(core.balance(c, core.PLATFORM) - fee0, 5000)
        self.assertEqual(co.call("POST", "/api/jobs/%d/approve" % j)[0], 409)  # no double pay

    def test_cannot_post_without_money(self):
        co = person("company"); s, d = co.call("POST", "/api/jobs", dict(kind="field", title="Deliver", descr="something long", pay=100))
        self.assertEqual(s, 402)

    def test_only_one_worker_gets_job(self):
        co, a, b = funded_company(), person("worker"), person("worker"); j = field_job(co)
        r = [a.call("POST", "/api/jobs/%d/claim" % j)[0], b.call("POST", "/api/jobs/%d/claim" % j)[0]]
        self.assertEqual(sorted(r), [200, 409])

    def test_wrong_roles_blocked(self):
        co, dev, w = funded_company(), person("developer"), person("worker"); j = field_job(co)
        self.assertEqual(dev.call("POST", "/api/jobs/%d/claim" % j)[0], 403)
        self.assertEqual(w.call("POST", "/api/jobs", dict(kind="field", title="abcd", descr="abcdefghijk", pay=100))[0], 403)
        self.assertEqual(w.call("POST", "/api/jobs/%d/approve" % j)[0], 403)
        self.assertEqual(w.call("POST", "/api/jobs/%d/cancel" % j)[0], 403)
        other = funded_company(); self.assertEqual(other.call("POST", "/api/jobs/%d/cancel" % j)[0], 403)

    def test_cancel_refunds_only_open(self):
        co, w = funded_company(), person("worker"); j = field_job(co, 300)
        self.assertEqual(co.call("POST", "/api/jobs/%d/cancel" % j)[0], 200); self.assertEqual(balance(co), 20000 * 100)
        j2 = field_job(co); w.call("POST", "/api/jobs/%d/claim" % j2); self.assertEqual(co.call("POST", "/api/jobs/%d/cancel" % j2)[0], 409)

    def test_tech_project_hire_price_difference_released(self):
        co, d1, d2 = funded_company(), person("developer"), person("developer")
        s, r = co.call("POST", "/api/jobs", dict(kind="tech", title="Stock page", descr="Build a stock page", pay=8000)); j = r["id"]
        self.assertEqual(d1.call("POST", "/api/jobs/%d/apply" % j, {"price": 9000, "msg": "I can build this"})[0], 400)  # over budget
        self.assertEqual(d1.call("POST", "/api/jobs/%d/apply" % j, {"price": 6000, "msg": "I can build this"})[0], 200)
        self.assertEqual(d1.call("POST", "/api/jobs/%d/apply" % j, {"price": 6000, "msg": "I can build this"})[0], 409)
        d2.call("POST", "/api/jobs/%d/apply" % j, {"price": 7000, "msg": "Experienced dev here"})
        apps = co.call("GET", "/api/jobs/%d" % j)[1]["applications"]; self.assertEqual(len(apps), 2)
        a1 = [a for a in apps if a["price"] == 600000][0]
        self.assertEqual(co.call("POST", "/api/jobs/%d/hire" % j, {"app_id": a1["id"]})[0], 200)
        self.assertEqual(balance(co), 20000 * 100 - 600000)
        self.assertEqual(d2.call("POST", "/api/jobs/%d/submit" % j, {"note": "done", "link": "https://x.io"})[0], 409)
        self.assertEqual(d1.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished work", "link": "javascript:alert(1)"})[0], 400)
        self.assertEqual(d1.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished work", "link": "https://git.io/x"})[0], 200)
        co.call("POST", "/api/jobs/%d/approve" % j, {"stars": 4}); self.assertEqual(balance(d1), 600000 - 60000)

    def test_rejections_then_dispute_resolved_by_admin(self):
        co, w = funded_company(), person("worker"); j = field_job(co, 500); w.call("POST", "/api/jobs/%d/claim" % j)
        for i in range(3):
            self.assertEqual(w.call("POST", "/api/jobs/%d/submit" % j, {"note": "attempt %d" % i, "photo": JPG})[0], 200)
            self.assertEqual(co.call("POST", "/api/jobs/%d/reject" % j, {"reason": "not right"})[0], 200)
        self.assertEqual(co.call("GET", "/api/jobs/%d" % j)[1]["status"], "disputed")
        self.assertEqual(co.call("POST", "/api/admin/jobs/%d/resolve" % j, {"pay_worker": True})[0], 403)
        adm = person("worker")
        with core.tx() as c: c.execute("UPDATE users SET is_admin=1 WHERE id=?", (adm.id,))
        ad = Client(); ad.call("POST", "/api/login", {"email": "u%d@x.com" % n[0], "password": "password1"})
        self.assertEqual(ad.call("POST", "/api/admin/jobs/%d/resolve" % j, {"pay_worker": False})[0], 200)
        self.assertEqual(balance(co), 20000 * 100); self.assertEqual(balance(w), 0)

def notes(c): return [x["text"] for x in c.call("GET", "/api/notifications")[1]["notes"]]
def phone_person(role, phone, city="Hyderabad", **kw):
    n[0] += 1; c = Client()
    s, d = c.call("POST", "/api/signup", dict(email="p%d@x.com" % n[0], password="password1", role=role, name="P %d" % n[0], city=city, phone=phone, **kw)); assert s == 201, d
    c.id = d["id"]; return c

class TestAlerts(unittest.TestCase):
    def test_flow_alerts_reach_the_right_people(self):
        near = phone_person("worker", "9876500001", "Hyderabad"); far = phone_person("worker", "9876500002", "Chennai"); co = funded_company()
        j = field_job(co, 400, city="Hyderabad")
        self.assertTrue(any("New job near you" in t for t in notes(near)))
        self.assertFalse(any("New job" in t for t in notes(far)))
        near.call("POST", "/api/jobs/%d/claim" % j)    # unverified near worker is stopped (400+ Rs)
        with core.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox WHERE to_phone='+919876500001'").fetchone()[0], 1)
        w = person("worker"); w.call("POST", "/api/jobs/%d/claim" % j); self.assertTrue(any("took your job" in t for t in notes(co)))
        w.call("POST", "/api/jobs/%d/submit" % j, {"note": "all done", "photo": JPG}); self.assertTrue(any("Please approve" in t for t in notes(co)))
        co.call("POST", "/api/jobs/%d/approve" % j); self.assertTrue(any("You're paid Rs 360" in t for t in notes(w)))
        self.assertEqual(w.call("GET", "/api/unread")[1]["unread"], 0)
    def test_optout_and_daily_cap_and_bad_phone(self):
        quiet = phone_person("worker", "9876500003"); quiet.call("PUT", "/api/me", {"name": "Q", "alerts": False, "phone": "9876500003", "city": "Hyderabad"})
        bad = phone_person("worker", "12345"); co = funded_company()
        for i in range(7): field_job(co, 100, city="Hyderabad")
        with core.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox WHERE to_phone='+919876500003'").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox WHERE user_id=?", (bad.id,)).fetchone()[0], 0)
        loud = phone_person("worker", "9876500004")
        for i in range(8): field_job(co, 100, city="Hyderabad")
        with core.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM outbox WHERE user_id=? AND kind='newjob'", (loud.id,)).fetchone()[0], 5)
        self.assertEqual(len([t for t in notes(loud) if "New job" in t]), 8)      # all still visible in the app
    def test_outbox_sends_to_your_sender(self):
        got = []
        class Hk(__import__("http.server").server.BaseHTTPRequestHandler):
            def do_POST(self): got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))); self.send_response(200); self.end_headers()
            def log_message(self, *a): pass
        hs = ThreadingHTTPServer(("127.0.0.1", 0), Hk); threading.Thread(target=hs.serve_forever, daemon=True).start()
        core.MSG_WEBHOOK = "http://127.0.0.1:%d/" % hs.server_address[1]
        try:
            phone_person("worker", "9876500005", "Nizamabad"); field_job(funded_company(), 100, city="Nizamabad", title="Unique Nizamabad delivery")
            core.send_outbox()
        finally: core.MSG_WEBHOOK = None; hs.shutdown()
        mine = [g for g in got if g["to"] == "+919876500005"]
        self.assertEqual(len(mine), 1); self.assertIn("Unique Nizamabad delivery", mine[0]["text"])
        with core.db() as c: self.assertEqual(c.execute("SELECT status FROM outbox WHERE to_phone='+919876500005'").fetchone()[0], "sent")

class TestIdCheck(unittest.TestCase):
    def test_unverified_blocked_then_verified(self):
        co = funded_company(); w = person("worker", verified=False); j = field_job(co, 500); small = field_job(co, 100)
        s, d = w.call("POST", "/api/jobs/%d/claim" % j); self.assertEqual(s, 403); self.assertIn("Verify your ID", d["error"])
        self.assertEqual(w.call("POST", "/api/jobs/%d/claim" % small)[0], 200)            # cheap jobs stay open to everyone
        self.assertEqual(w.call("POST", "/api/kyc", {"id_type": "aadhaar", "last4": "123456", "id_photo": JPG, "selfie": JPG})[0], 400)  # full number refused
        self.assertEqual(w.call("POST", "/api/kyc", {"id_type": "aadhaar", "last4": "1234", "id_photo": "nope", "selfie": JPG})[0], 400)
        self.assertEqual(w.call("POST", "/api/kyc", {"id_type": "aadhaar", "last4": "1234", "id_photo": JPG, "selfie": JPG})[0], 201)
        self.assertEqual(w.call("GET", "/api/kyc")[1]["status"], "pending"); self.assertEqual(w.call("POST", "/api/kyc", {"id_type": "pan", "last4": "ABCD", "id_photo": JPG, "selfie": JPG})[0], 409)
        self.assertEqual(w.call("GET", "/api/admin/kyc")[0], 403)
        adm = person("worker"); 
        with core.tx() as c: c.execute("UPDATE users SET is_admin=1 WHERE id=?", (adm.id,))
        a = Client(); a.call("POST", "/api/login", {"email": "u%d@x.com" % n[0], "password": "password1"})
        self.assertIn(w.id, [x["user_id"] for x in a.call("GET", "/api/admin/kyc")[1]["pending"]])
        self.assertEqual(a.call("GET", "/api/kyc/%d/id" % w.id)[0], 200)
        self.assertEqual(w.call("GET", "/api/kyc/%d/id" % w.id)[0], 403)                   # ID photo: admin only
        self.assertEqual(co.call("GET", "/api/kyc/%d/selfie" % w.id)[0], 200)             # company with this worker on a job sees the selfie
        stranger = funded_company(); self.assertEqual(stranger.call("GET", "/api/kyc/%d/selfie" % w.id)[0], 403)
        self.assertEqual(a.call("POST", "/api/admin/kyc/%d/approve" % w.id)[0], 200)
        self.assertEqual(w.call("POST", "/api/jobs/%d/claim" % j)[0], 200)
    def test_rejected_can_retry(self):
        w = person("worker", verified=False); w.call("POST", "/api/kyc", {"id_type": "pan", "last4": "ABCD", "id_photo": JPG, "selfie": JPG})
        with core.tx() as c: core.kyc_decide(c, w.id, False, "Selfie is blurry")
        self.assertEqual(w.call("GET", "/api/kyc")[1]["status"], "rejected")
        self.assertEqual(w.call("POST", "/api/kyc", {"id_type": "pan", "last4": "ABCD", "id_photo": JPG, "selfie": JPG})[0], 201)

class TestChat(unittest.TestCase):
    def test_company_and_worker_talk_outsiders_cannot_read(self):
        co, w, other = funded_company(), person("worker"), person("worker"); j = field_job(co)
        self.assertEqual(w.call("POST", "/api/jobs/%d/messages" % j, {"body": "Is the godown open at 9?"})[0], 201)
        self.assertEqual(co.call("POST", "/api/jobs/%d/messages" % j, {"body": "Yes", "with": w.id})[0], 201)
        d = w.call("GET", "/api/jobs/%d/messages" % j)[1]; self.assertEqual([m["body"] for m in d["messages"]], ["Is the godown open at 9?", "Yes"])
        self.assertEqual(other.call("GET", "/api/jobs/%d/messages" % j)[1]["messages"], [])        # own empty thread, never worker's
        self.assertEqual(co.call("GET", "/api/jobs/%d/messages?with=%d" % (j, other.id))[0], 403)   # company can only open threads that exist
        stranger = funded_company(); self.assertEqual(stranger.call("GET", "/api/jobs/%d/messages?with=%d" % (j, w.id))[0], 403)
        self.assertEqual(co.call("POST", "/api/jobs/%d/messages" % j, {"body": "hi", "with": 999999})[0], 403)
        self.assertEqual(w.call("POST", "/api/jobs/%d/messages" % j, {"body": "   "})[0], 400)
        self.assertTrue(w.call("GET", "/api/unread")[1]["messages"] == 0)
    def test_taken_job_closes_to_others_and_dev_cannot_chat_field(self):
        co, w, late, dev = funded_company(), person("worker"), person("worker"), person("developer"); j = field_job(co)
        w.call("POST", "/api/jobs/%d/claim" % j)
        self.assertEqual(late.call("POST", "/api/jobs/%d/messages" % j, {"body": "still free?"})[0], 403)
        self.assertEqual(dev.call("POST", "/api/jobs/%d/messages" % j, {"body": "hello there"})[0], 403)
    def test_message_flood_limited(self):
        co, w = funded_company(), person("worker"); j = field_job(co)
        codes = [w.call("POST", "/api/jobs/%d/messages" % j, {"body": "x%d" % i})[0] for i in range(18)]
        self.assertEqual(codes.count(429), 3)

class TestNearAndGuide(unittest.TestCase):
    def test_distance_sort_and_far_flag(self):
        co = funded_company(); a = field_job(co, 150, city="Hyderabad"); b = field_job(co, 150, city="Pune")
        c0 = Client(); jobs = c0.call("GET", "/api/jobs?near=Hyderabad&radius=50")[1]["jobs"]
        ids = [x["id"] for x in jobs]; self.assertIn(a, ids); self.assertNotIn(b, ids)
        mine = [x for x in jobs if x["id"] == a][0]; self.assertLess(mine["distance_km"], 1); self.assertFalse(mine["far"])
        allj = c0.call("GET", "/api/jobs?lat=17.44&lng=78.50")[1]["jobs"]
        pos = {x["id"]: i for i, x in enumerate(allj)}; self.assertLess(pos[a], pos[b])
        pune = [x for x in allj if x["id"] == b][0]; self.assertTrue(pune["far"]); self.assertGreater(pune["distance_km"], 400)
        self.assertEqual(c0.call("GET", "/api/jobs?lat=abc&lng=1")[0], 200)                  # junk location never breaks the list
        self.assertNotIn("lat", json.dumps(allj))                                             # exact job spot is not exposed
    def test_gps_outside_india_ignored(self):
        co = funded_company(); s, d = co.call("POST", "/api/jobs", dict(kind="field", title="Somewhere", descr="Do the thing", pay=100, city="Pune", lat=51.5, lng=-0.1))
        j = Client().call("GET", "/api/jobs?near=Pune&radius=5")[1]["jobs"]; self.assertIn(d["id"], [x["id"] for x in j])
    def test_price_guide_estimate_then_real_data(self):
        c0 = Client(); g = c0.call("GET", "/api/price-guide?category=delivery&qty=10&city=Hyderabad")[1]["guide"]
        self.assertEqual(g["basis"], "estimate"); self.assertEqual(g["fair"], 27000); self.assertLess(g["low"], g["fair"]); self.assertGreater(g["high"], g["fair"]); self.assertNotIn("recent", g)
        self.assertEqual(c0.call("GET", "/api/price-guide?category=nope")[0], 400)
        co = funded_company(2000)
        for i in range(5):
            s, d = co.call("POST", "/api/jobs", dict(kind="field", title="Packing job %d" % i, descr="Pack the bags", pay=300 + i, city="Nellore", category="packing", qty=20)); w = person("worker")
            w.call("POST", "/api/jobs/%d/claim" % d["id"]); w.call("POST", "/api/jobs/%d/submit" % d["id"], {"note": "done ok", "photo": JPG}); co.call("POST", "/api/jobs/%d/approve" % d["id"])
        g = c0.call("GET", "/api/price-guide?category=packing&qty=20&city=Nellore")[1]["guide"]; self.assertEqual(g["recent"]["n"], 5); self.assertEqual(g["recent"]["median"], 30200)
        self.assertEqual(co.call("POST", "/api/jobs", dict(kind="tech", title="Wrong cat", descr="Something to do", pay=100, category="delivery"))[0], 400)

import hmac, hashlib, http.server
class FakeRzp(http.server.BaseHTTPRequestHandler):
    calls = []; n = [0]
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}"); FakeRzp.calls.append((self.path, body, dict(self.headers))); FakeRzp.n[0] += 1
        pre = {"/v1/orders": "order_", "/v1/contacts": "cont_", "/v1/fund_accounts": "fa_", "/v1/payouts": "pout_"}[self.path]
        out = json.dumps({"id": pre + str(FakeRzp.n[0]), "status": "queued"}).encode(); self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass

def rzp_on():
    srv_ = ThreadingHTTPServer(("127.0.0.1", 0), FakeRzp); threading.Thread(target=srv_.serve_forever, daemon=True).start()
    os.environ.update(RAZORPAY_BASE="http://127.0.0.1:%d" % srv_.server_address[1], RAZORPAY_KEY_ID="rzp_test_x", RAZORPAY_KEY_SECRET="sekret", RAZORPAY_WEBHOOK_SECRET="whsec", RAZORPAYX_ACCOUNT="2323230000000001")
    FakeRzp.calls.clear(); return srv_
def rzp_off(srv_):
    for k in ("RAZORPAY_BASE", "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET", "RAZORPAYX_ACCOUNT"): os.environ.pop(k, None)
    srv_.shutdown()
def sig(order, pay): return hmac.new(b"sekret", ("%s|%s" % (order, pay)).encode(), hashlib.sha256).hexdigest()
def hook(c, event, payload, secret=b"whsec"):
    raw = json.dumps({"event": event, "payload": payload}).encode(); r = urllib.request.Request("http://127.0.0.1:%d/api/webhooks/razorpay" % PORT, raw, {"X-Razorpay-Signature": hmac.new(secret, raw, hashlib.sha256).hexdigest()}, method="POST")
    try: return urllib.request.urlopen(r).status
    except urllib.error.HTTPError as e: return e.code

class TestRazorpayIn(unittest.TestCase):
    def test_topup_credited_once_and_only_when_proven(self):
        f = rzp_on()
        try:
            co, other = person("company"), person("company")
            self.assertEqual(co.call("POST", "/api/wallet/topup", {"amount": 100})[0], 403)           # test-money shortcut is off when Razorpay is on
            s, o = co.call("POST", "/api/wallet/order", {"amount": 1500}); self.assertEqual(s, 200); self.assertEqual(o["amount"], 150000)
            self.assertEqual(co.call("POST", "/api/wallet/order", {"amount": 5})[0], 400)
            self.assertEqual(co.call("POST", "/api/wallet/verify", {"order_id": o["order_id"], "payment_id": "pay_1", "signature": "forged"})[0], 400); self.assertEqual(balance(co), 0)
            self.assertEqual(other.call("POST", "/api/wallet/verify", {"order_id": o["order_id"], "payment_id": "pay_1", "signature": sig(o["order_id"], "pay_1")})[0], 404)   # someone else's order
            self.assertEqual(co.call("POST", "/api/wallet/verify", {"order_id": o["order_id"], "payment_id": "pay_1", "signature": sig(o["order_id"], "pay_1")})[0], 200); self.assertEqual(balance(co), 150000)
            co.call("POST", "/api/wallet/verify", {"order_id": o["order_id"], "payment_id": "pay_1", "signature": sig(o["order_id"], "pay_1")}); self.assertEqual(balance(co), 150000)   # replay
            pl = {"payment": {"entity": {"id": "pay_1", "order_id": o["order_id"], "amount": 150000}}}
            self.assertEqual(hook(co, "payment.captured", pl), 200); self.assertEqual(balance(co), 150000)   # webhook after browser: no double credit
            self.assertEqual(hook(co, "payment.captured", pl, b"wrong"), 400)
            s, o2 = co.call("POST", "/api/wallet/order", {"amount": 200})
            hook(co, "payment.captured", {"payment": {"entity": {"id": "pay_2", "order_id": o2["order_id"], "amount": 5}}}); self.assertEqual(balance(co), 150000)    # wrong amount: ignored
            hook(co, "payment.captured", {"payment": {"entity": {"id": "pay_3", "order_id": o2["order_id"], "amount": 20000}}}); self.assertEqual(balance(co), 170000)  # webhook first (browser closed)
            self.assertEqual(co.call("POST", "/api/wallet/verify", {"order_id": o2["order_id"], "payment_id": "pay_3", "signature": sig(o2["order_id"], "pay_3")})[0], 200); self.assertEqual(balance(co), 170000)
            self.assertEqual(hook(co, "payment.captured", {"payment": {"entity": {"id": "pay_9", "order_id": "order_unknown", "amount": 1}}}), 200)
        finally: rzp_off(f)
    def test_order_refused_without_razorpay(self):
        co = person("company"); self.assertEqual(co.call("POST", "/api/wallet/order", {"amount": 500})[0], 403)

class TestRazorpayOut(unittest.TestCase):
    def earner(self, amount=1000):
        co, w = funded_company(), person("worker"); j = field_job(co, amount); w.call("POST", "/api/jobs/%d/claim" % j)
        w.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished", "photo": JPG}); co.call("POST", "/api/jobs/%d/approve" % j); return w
    def test_auto_payout_lifecycle(self):
        w = self.earner(); f = rzp_on()
        try:
            self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 400})[0], 201)
            core.process_payouts(); core.process_payouts()                                                  # second pass must not pay again
            with core.db() as c: mine_id = c.execute("SELECT id FROM payouts WHERE user_id=?", (w.id,)).fetchone()[0]
            mine = [c for c in FakeRzp.calls if c[0] == "/v1/payouts" and c[1]["reference_id"] == "wh-payout-%d" % mine_id]; self.assertEqual(len(mine), 1)    # sent once, not twice
            po = mine[0]; self.assertEqual(po[1]["amount"], 40000); self.assertEqual(po[1]["mode"], "UPI"); self.assertTrue(po[2].get("X-Payout-Idempotency", "").startswith("wh-payout-"))
            with core.db() as c: row = c.execute("SELECT * FROM payouts WHERE user_id=?", (w.id,)).fetchone()
            self.assertEqual(row["status"], "processing")
            with core.tx() as c:
                with self.assertRaises(core.ApiError): core.payout_decide(c, row["id"], True)               # admin cannot also pay it by hand
            self.assertEqual(hook(w, "payout.processed", {"payout": {"entity": {"id": row["ref"]}}}), 200)
            with core.db() as c: self.assertEqual(c.execute("SELECT status FROM payouts WHERE id=?", (row["id"],)).fetchone()[0], "paid")
            hook(w, "payout.failed", {"payout": {"entity": {"id": row["ref"]}}}); self.assertEqual(balance(w), 50000)      # late "failed" after paid does nothing
            hook(w, "payout.reversed", {"payout": {"entity": {"id": row["ref"]}}}); self.assertEqual(balance(w), 90000)    # reversal gives the money back
        finally: rzp_off(f)
    def test_failed_payout_returns_money(self):
        w = self.earner(); f = rzp_on()
        try:
            w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 900}); self.assertEqual(balance(w), 0); core.process_payouts()
            with core.db() as c: ref = c.execute("SELECT ref FROM payouts WHERE user_id=?", (w.id,)).fetchone()[0]
            hook(w, "payout.failed", {"payout": {"entity": {"id": ref}}}); self.assertEqual(balance(w), 90000)
            hook(w, "payout.failed", {"payout": {"entity": {"id": ref}}}); self.assertEqual(balance(w), 90000)       # repeated webhook: still once
        finally: rzp_off(f)
    def test_hold_and_roles(self):
        w = self.earner(); core.PAYOUT_HOLD_HOURS = 24
        try:
            self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 500})[0], 400)        # fresh earnings are on hold
            self.assertEqual(w.call("GET", "/api/wallet")[1]["withdrawable"], 0)
            with core.tx() as c: c.execute("UPDATE ledger SET ts=ts-90000 WHERE user_id=? AND kind='earn'", (w.id,))
            self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 500})[0], 201)
        finally: core.PAYOUT_HOLD_HOURS = 0
        co = funded_company(); self.assertEqual(co.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 500})[0], 403)
    def test_manual_fallback_when_razorpay_keeps_refusing(self):
        class Bad(http.server.BaseHTTPRequestHandler):
            def do_POST(self): self.rfile.read(int(self.headers["Content-Length"])); self.send_response(400); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
            def log_message(self, *a): pass
        w = self.earner(); b = ThreadingHTTPServer(("127.0.0.1", 0), Bad); threading.Thread(target=b.serve_forever, daemon=True).start()
        os.environ.update(RAZORPAY_BASE="http://127.0.0.1:%d" % b.server_address[1], RAZORPAY_KEY_ID="k", RAZORPAY_KEY_SECRET="s", RAZORPAYX_ACCOUNT="1")
        try:
            w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 500})
            for i in range(4): core.process_payouts()
            with core.db() as c: row = c.execute("SELECT * FROM payouts WHERE user_id=?", (w.id,)).fetchone()
            self.assertEqual((row["status"], row["manual"]), ("requested", 1))
            with core.tx() as c: core.payout_decide(c, row["id"], True)                                          # now admin may handle it by hand
        finally:
            for k in ("RAZORPAY_BASE", "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAYX_ACCOUNT"): os.environ.pop(k, None)
            b.shutdown()

class TestPush(unittest.TestCase):
    def test_push_registration_and_delivery(self):
        got = []
        class P(http.server.BaseHTTPRequestHandler):
            def do_POST(self): got.append((self.path, self.headers.get("Authorization"))); self.send_response(201); self.send_header("Content-Length", "0"); self.end_headers()
            def log_message(self, *a): pass
        ps = ThreadingHTTPServer(("127.0.0.1", 0), P); threading.Thread(target=ps.serve_forever, daemon=True).start()
        ep = "http://127.0.0.1:%d/push/abc-secret" % ps.server_address[1]
        w, co = person("worker"), funded_company()
        self.assertEqual(w.call("POST", "/api/push/subscribe", {"endpoint": ep})[0], 400)                        # only real push services allowed
        os.environ["WORKHUB_PUSH_ALLOW_ANY"] = "1"
        try:
            self.assertEqual(w.call("POST", "/api/push/subscribe", {"endpoint": ep})[0], 200)
            j = field_job(co, 100); w.call("POST", "/api/jobs/%d/claim" % j)                                     # company gets an alert, worker nothing
            co2 = Client(); self.assertEqual(co2.call("POST", "/api/push/peek", {"endpoint": "http://nope"})[0], 404)
            with core.tx() as c: core.notify(c, w.id, "Test ping for you", "#/alerts")
            import webpush; webpush.process_queue(core.db, core.tx)
            mine = [g for g in got if g[0] == "/push/abc-secret"]; self.assertEqual(len(mine), 1); self.assertTrue(mine[0][1].startswith("vapid t="))
            s, d = Client().call("POST", "/api/push/peek", {"endpoint": ep}); self.assertEqual(s, 200); self.assertEqual(d["body"], "Test ping for you")
            webpush.process_queue(core.db, core.tx); self.assertEqual(len([g for g in got if g[0] == "/push/abc-secret"]), 1)   # queue emptied
            self.assertEqual(w.call("POST", "/api/push/unsubscribe", {"endpoint": ep})[0], 200)
        finally: os.environ.pop("WORKHUB_PUSH_ALLOW_ANY", None); ps.shutdown()
    def test_key_and_manifest_and_sw(self):
        a = Client(); s, d = a.call("GET", "/api/push/key"); self.assertEqual(s, 200); self.assertGreater(len(d["key"]), 60)
        self.assertEqual(a.call("GET", "/manifest.webmanifest")[0], 200); self.assertEqual(a.call("GET", "/sw.js")[0], 200)
        self.assertEqual(a.call("GET", "/.well-known/assetlinks.json")[0], 404)

class TestRatings(unittest.TestCase):
    def finished(self):
        co, w = funded_company(), person("worker"); j = field_job(co, 500); w.call("POST", "/api/jobs/%d/claim" % j); w.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished", "photo": JPG}); return co, w, j
    def test_two_way_ratings_once_each_and_only_after_paid(self):
        co, w, j = self.finished()
        self.assertEqual(w.call("POST", "/api/jobs/%d/review" % j, {"stars": 5})[0], 409)                    # not finished yet
        co.call("POST", "/api/jobs/%d/approve" % j, {"stars": 4, "text": "Good"})
        self.assertEqual(w.call("POST", "/api/jobs/%d/review" % j, {"stars": 9})[0], 400)
        self.assertEqual(w.call("POST", "/api/jobs/%d/review" % j, {"stars": 5, "text": "Paid fast"})[0], 200)
        self.assertEqual(w.call("POST", "/api/jobs/%d/review" % j, {"stars": 1})[0], 409)                    # no second go, no revenge edit
        self.assertEqual(co.call("POST", "/api/jobs/%d/review" % j, {"stars": 1})[0], 409)                   # company already rated at approval
        self.assertEqual(person("worker").call("POST", "/api/jobs/%d/review" % j, {"stars": 1})[0], 403)
        wp = Client().call("GET", "/api/users/%d" % w.id)[1]; self.assertEqual(wp["rating"], {"count": 1, "avg": 4.0}); self.assertEqual(wp["reviews"][0]["text"], "Good")
        cp = Client().call("GET", "/api/users/%d" % co.id)[1]; self.assertEqual(cp["rating"]["avg"], 5.0)
        self.assertNotIn("email", json.dumps(wp)); self.assertNotIn("phone", json.dumps(wp)); self.assertEqual(Client().call("GET", "/api/users/999999")[0], 404)
    def test_on_time_percentage(self):
        w = person("worker"); co = funded_company(5000); late_ids = []
        for i in range(4):
            j = field_job(co, 100); w.call("POST", "/api/jobs/%d/claim" % j)
            if i == 0:
                with core.tx() as c: c.execute("UPDATE jobs SET due_at=? WHERE id=?", (core.now() - 60, j))
            w.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished", "photo": JPG}); co.call("POST", "/api/jobs/%d/approve" % j)
        self.assertEqual(Client().call("GET", "/api/users/%d" % w.id)[1]["on_time"], 75)
        w2 = person("worker"); self.assertIsNone(Client().call("GET", "/api/users/%d" % w2.id)[1]["on_time"])         # too few jobs to judge

class TestLiveLocation(unittest.TestCase):
    def test_share_view_purge_and_privacy(self):
        co, w, other = funded_company(), person("worker"), person("worker"); j = field_job(co, 200, city="Hyderabad")
        self.assertEqual(w.call("POST", "/api/jobs/%d/location" % j, {"lat": 17.4, "lng": 78.5})[0], 409)       # not on the job yet
        w.call("POST", "/api/jobs/%d/claim" % j)
        self.assertEqual(co.call("GET", "/api/jobs/%d/location" % j)[1], {"sharing": False})                      # worker has not opted in
        self.assertEqual(other.call("POST", "/api/jobs/%d/location" % j, {"lat": 17.4, "lng": 78.5})[0], 409)
        self.assertEqual(w.call("POST", "/api/jobs/%d/location" % j, {"lat": 51.5, "lng": -0.1})[0], 400)
        self.assertEqual(w.call("POST", "/api/jobs/%d/location" % j, {"lat": "x", "lng": 1})[0], 400)
        self.assertEqual(w.call("POST", "/api/jobs/%d/location" % j, {"lat": 17.30, "lng": 78.40, "acc": 12})[0], 200)
        w.call("POST", "/api/jobs/%d/location" % j, {"lat": 17.31, "lng": 78.41})          # inside 5 s: ignored
        d = co.call("GET", "/api/jobs/%d/location" % j)[1]
        self.assertTrue(d["sharing"]); self.assertEqual(len(d["trail"]), 1); self.assertGreater(d["to_spot_km"], 5); self.assertGreater(d["eta_min"], 5); self.assertEqual(d["spot"]["lat"], 17.385)
        self.assertEqual(other.call("GET", "/api/jobs/%d/location" % j)[0], 403)
        self.assertEqual(funded_company().call("GET", "/api/jobs/%d/location" % j)[0], 403)
        self.assertEqual(Client().call("GET", "/api/jobs/%d/location" % j)[0], 401)
        self.assertEqual(w.call("GET", "/api/jobs/%d" % j)[1]["spot"]["lat"], 17.385)                          # the worker gets the spot to navigate; others never
        self.assertNotIn("spot", co.call("GET", "/api/jobs/%d" % j)[1]); self.assertNotIn("spot", other.call("GET", "/api/jobs/%d" % j)[1])
        w.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished", "photo": JPG})                            # sharing ends when work is handed in
        self.assertEqual(co.call("GET", "/api/jobs/%d/location" % j)[1], {"sharing": False})
        with core.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM track WHERE job_id=?", (j,)).fetchone()[0], 0)
        self.assertEqual(w.call("POST", "/api/jobs/%d/location" % j, {"lat": 17.4, "lng": 78.5})[0], 409)
    def test_stale_points_and_trail_cap(self):
        co, w = funded_company(), person("worker"); j = field_job(co, 200); w.call("POST", "/api/jobs/%d/claim" % j)
        with core.tx() as c:
            for i in range(60): c.execute("INSERT INTO track(job_id,lat,lng,acc,ts) VALUES(?,?,?,?,?)", (j, 17.3 + i / 1000, 78.4, 5, core.now() - 3000 + i))
        w.call("POST", "/api/jobs/%d/location" % j, {"lat": 17.5, "lng": 78.4})
        with core.db() as c: self.assertLessEqual(c.execute("SELECT COUNT(*) FROM track WHERE job_id=?", (j,)).fetchone()[0], 40)
        with core.tx() as c: c.execute("UPDATE track SET ts=ts-2000 WHERE job_id=?", (j,))
        d = co.call("GET", "/api/jobs/%d/location" % j)[1]; self.assertFalse(d["sharing"]); self.assertGreater(d["age_s"], 600)       # shows "last seen", not live
        core.tick()                                                                                       # tick keeps only in-progress jobs' tracks
    def test_tech_jobs_are_never_tracked(self):
        co, d = funded_company(), person("developer"); s, r = co.call("POST", "/api/jobs", dict(kind="tech", title="Build site", descr="A simple site please", pay=500)); d.call("POST", "/api/jobs/%d/apply" % r["id"], {"price": 400, "msg": "I can do this well"})
        co.call("POST", "/api/jobs/%d/hire" % r["id"], {"app_id": co.call("GET", "/api/jobs/%d" % r["id"])[1]["applications"][0]["id"]})
        self.assertEqual(d.call("POST", "/api/jobs/%d/location" % r["id"], {"lat": 17.4, "lng": 78.5})[0], 409)   # tracking is for field jobs only

class TestReviewFixes(unittest.TestCase):
    def test_reopened_hired_project_never_overdraws_wallet(self):
        co, dv = funded_company(1000), person("developer")
        s, r = co.call("POST", "/api/jobs", dict(kind="tech", title="Small site", descr="A small site please", pay=800)); j = r["id"]
        dv.call("POST", "/api/jobs/%d/apply" % j, {"price": 300, "msg": "I can do this one"}); aid = co.call("GET", "/api/jobs/%d" % j)[1]["applications"][0]["id"]
        co.call("POST", "/api/jobs/%d/hire" % j, {"app_id": aid}); self.assertEqual(balance(co), 70000)                  # 1000 - 300 held
        co.call("POST", "/api/jobs", dict(kind="field", title="Use the money", descr="Spend the rest here", pay=700))     # company spends the rest
        self.assertEqual(balance(co), 0)
        dv.call("POST", "/api/jobs/%d/abandon" % j); self.assertGreaterEqual(balance(co), 0)                               # no negative wallet
        self.assertEqual(co.call("GET", "/api/jobs/%d" % j)[1]["pay"], 30000)
        co.call("POST", "/api/jobs/%d/cancel" % j); self.assertEqual(balance(co), 30000)                                   # exactly the held money returns
    def test_one_account_cannot_be_guessed_from_many_places(self):
        c = Client(); codes = [c.call("POST", "/api/login", {"email": "victim@x.com", "password": "guess%d" % i})[0] for i in range(12)]
        self.assertEqual(codes[:10], [401] * 10); self.assertEqual(codes[10:], [429, 429])
    def test_admin_credit_is_recorded(self):
        adm = person("worker")
        with core.tx() as c: c.execute("UPDATE users SET is_admin=1 WHERE id=?", (adm.id,))
        a = Client(); a.call("POST", "/api/login", {"email": "u%d@x.com" % n[0], "password": "password1"})
        co = person("company"); em = "u%d@x.com" % n[0]
        self.assertEqual(a.call("POST", "/api/admin/credit", {"email": em, "amount": 500})[0], 200)
        self.assertIn("Added by support", co.call("GET", "/api/wallet")[1]["ledger"][0]["note"])

class TestConcurrency(unittest.TestCase):
    def test_many_at_once_never_double(self):
        co = funded_company(); j = field_job(co, 500); ws = [person("worker") for _ in range(12)]; res = []
        th = [threading.Thread(target=lambda w=w: res.append(w.call("POST", "/api/jobs/%d/claim" % j)[0])) for w in ws]
        [x.start() for x in th]; [x.join() for x in th]; self.assertEqual(sorted(res).count(200), 1)
        winner = ws[res.index(200)] if False else [w for w in ws if w.call("GET", "/api/jobs/%d" % j)[1].get("worker_id") == w.id][0]
        winner.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished", "photo": JPG}); res.clear()
        th = [threading.Thread(target=lambda: res.append(co.call("POST", "/api/jobs/%d/approve" % j)[0])) for _ in range(10)]
        [x.start() for x in th]; [x.join() for x in th]
        self.assertEqual(sorted(res).count(200), 1); self.assertEqual(balance(winner), 45000)
        w = person("worker"); co2 = funded_company(); j2 = field_job(co2, 1000); w.call("POST", "/api/jobs/%d/claim" % j2); w.call("POST", "/api/jobs/%d/submit" % j2, {"note": "finished", "photo": JPG}); co2.call("POST", "/api/jobs/%d/approve" % j2)
        res.clear(); th = [threading.Thread(target=lambda: res.append(w.call("POST", "/api/payouts", {"upi": "aa@bank", "amount": 900})[0])) for _ in range(8)]
        [x.start() for x in th]; [x.join() for x in th]; self.assertEqual(sorted(res).count(201), 1); self.assertEqual(balance(w), 0)        # 8 withdrawals racing: only one fits
        with core.db() as c: total = c.execute("SELECT COALESCE(SUM(amount),0) FROM ledger").fetchone()[0]; held = c.execute("SELECT COALESCE(SUM(CASE WHEN status='open' THEN pay ELSE pay_final END),0) FROM jobs WHERE status IN ('open','assigned','submitted','disputed')").fetchone()[0]
        self.assertGreaterEqual(total, 0)

class TestAuto(unittest.TestCase):
    def test_silent_company_gets_worker_paid_and_late_worker_loses_job(self):
        co, w, lazy = funded_company(), person("worker"), person("worker")
        j = field_job(co, 200); w.call("POST", "/api/jobs/%d/claim" % j); w.call("POST", "/api/jobs/%d/submit" % j, {"note": "all done", "photo": JPG})
        j2 = field_job(co, 200); lazy.call("POST", "/api/jobs/%d/claim" % j2)
        j3 = field_job(co, 200)
        with core.tx() as c:
            c.execute("UPDATE jobs SET submitted_at=? WHERE id=?", (core.now() - 73 * 3600, j))
            c.execute("UPDATE jobs SET due_at=? WHERE id=?", (core.now() - 25 * 3600, j2))
            c.execute("UPDATE jobs SET expires_at=? WHERE id=?", (core.now() - 5, j3))
        before = balance(co); core.tick()
        self.assertEqual(balance(w), 18000)
        self.assertEqual(co.call("GET", "/api/jobs/%d" % j2)[1]["status"], "open")
        self.assertEqual(co.call("GET", "/api/jobs/%d" % j3)[1]["status"], "expired"); self.assertEqual(balance(co), before + 20000)
        with core.db() as c: self.assertEqual(c.execute("SELECT strikes FROM users WHERE id=?", (lazy.id,)).fetchone()[0], 1)
        core.tick(); self.assertEqual(balance(w), 18000)       # running again never pays twice

class TestPayouts(unittest.TestCase):
    def test_payout_rules(self):
        co, w = funded_company(), person("worker"); j = field_job(co, 1000); w.call("POST", "/api/jobs/%d/claim" % j)
        w.call("POST", "/api/jobs/%d/submit" % j, {"note": "finished", "photo": JPG}); co.call("POST", "/api/jobs/%d/approve" % j)
        self.assertEqual(balance(w), 90000)
        self.assertEqual(w.call("POST", "/api/payouts", {"upi": "bad", "amount": 200})[0], 400)
        self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 5000})[0], 400)   # more than balance
        self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 50})[0], 400)     # below minimum
        self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": -500})[0], 400)
        self.assertEqual(w.call("POST", "/api/payouts", {"upi": "ravi@okbank", "amount": 900})[0], 201); self.assertEqual(balance(w), 0)
        with core.db() as c: pid = c.execute("SELECT id FROM payouts WHERE user_id=?", (w.id,)).fetchone()[0]
        with core.tx() as c: core.payout_decide(c, pid, False)
        self.assertEqual(balance(w), 90000)
        with core.tx() as c:
            with self.assertRaises(core.ApiError): core.payout_decide(c, pid, True)

class TestSecurity(unittest.TestCase):
    def test_login_and_csrf(self):
        c = person("worker"); anon = Client()
        self.assertEqual(anon.call("GET", "/api/wallet")[0], 401)
        self.assertEqual(anon.call("POST", "/api/login", {"email": "u1@x.com", "password": "nope"})[0], 401)
        self.assertEqual(c.call("POST", "/api/payouts", {"upi": "a@bank", "amount": 100}, {"X-Requested-With": ""})[0], 403)
    def test_company_api_key_and_private_data(self):
        co = funded_company(); key = co.call("GET", "/api/me")[1]["user"]["api_key"]
        k = Client(); s, d = k.call("POST", "/api/v1/jobs", dict(kind="field", title="From RiceHub", descr="Deliver rice bags", pay=300, ref="order-77"), {"X-Api-Key": key, "X-Requested-With": ""})
        self.assertEqual(s, 201); self.assertEqual(k.call("GET", "/api/v1/jobs/%d" % d["id"], None, {"X-Api-Key": key})[1]["ref"], "order-77")
        self.assertEqual(k.call("POST", "/api/v1/jobs", {}, {"X-Api-Key": "bad"})[0], 401)
        s, d = k.call("POST", "/api/v1/jobs", dict(kind="field", title="Bad hook", descr="Deliver rice bags", pay=300, webhook_url="https://127.0.0.1/x"), {"X-Api-Key": key})
        self.assertEqual(s, 400)                                           # internal address refused
        w = person("worker"); pub = Client().call("GET", "/api/jobs")[1]["jobs"]; self.assertNotIn("api_key", json.dumps(pub)); self.assertNotIn("phone", json.dumps(pub))
        self.assertNotIn("api_key", json.dumps(w.call("GET", "/api/me")[1]))
    def test_rate_limit_blocks_guessing(self):
        r = [server.too_many("9.9.9.9", limit=3) for _ in range(5)]; self.assertEqual(r, [False, False, False, True, True])
    def test_static_and_traversal(self):
        a = Client(); s, b = a.call("GET", "/"); self.assertEqual(s, 200)
        s, b = a.call("GET", "/..%2fcore.py"); self.assertIn(b"WorkHub", b); self.assertNotIn(b"def tx", b)
    def test_money_never_float_garbage(self):
        co = funded_company()
        for bad in ("abc", "nan", "inf", -5, 0, 10 ** 12):
            self.assertEqual(co.call("POST", "/api/jobs", dict(kind="field", title="Deliver", descr="abcdefghijkl", pay=bad))[0], 400, bad)

if __name__ == "__main__": unittest.main()
