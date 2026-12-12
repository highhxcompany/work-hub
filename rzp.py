"""Razorpay: take money in (Checkout + webhook) and send money out (RazorpayX UPI payouts). Standard library only.
Set RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET (+ RAZORPAY_WEBHOOK_SECRET) to take payments.
Set RAZORPAYX_ACCOUNT (your RazorpayX account number) as well to pay workers automatically."""
import os, json, hmac, hashlib, base64, urllib.request, urllib.error

def cfg(k, d=""): return os.environ.get(k, d)
def base(): return cfg("RAZORPAY_BASE", "https://api.razorpay.com").rstrip("/")
def enabled(): return bool(cfg("RAZORPAY_KEY_ID") and cfg("RAZORPAY_KEY_SECRET"))
def auto_payouts(): return enabled() and bool(cfg("RAZORPAYX_ACCOUNT"))

class RzpError(Exception):
    def __init__(self, status, msg): self.status, self.msg = status, msg   # status 0 = network trouble (safe to retry)

def call(method, path, body=None, headers=None):
    tok = base64.b64encode((cfg("RAZORPAY_KEY_ID") + ":" + cfg("RAZORPAY_KEY_SECRET")).encode()).decode()
    req = urllib.request.Request(base() + path, json.dumps(body).encode() if body is not None else None, {"Authorization": "Basic " + tok, "Content-Type": "application/json", **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r: return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try: msg = json.loads(e.read()).get("error", {}).get("description", "")
        except Exception: msg = ""
        raise RzpError(e.code, msg or "Razorpay refused the request")
    except Exception: raise RzpError(0, "Could not reach Razorpay")

def create_order(amount_paise, receipt): return call("POST", "/v1/orders", {"amount": amount_paise, "currency": "INR", "receipt": receipt[:40]})

def _same(a, b): return hmac.compare_digest(str(a), str(b))
def verify_checkout(order_id, payment_id, sig):
    want = hmac.new(cfg("RAZORPAY_KEY_SECRET").encode(), (str(order_id) + "|" + str(payment_id)).encode(), hashlib.sha256).hexdigest()
    return bool(cfg("RAZORPAY_KEY_SECRET")) and _same(want, sig or "")
def verify_webhook(raw, sig):
    s = cfg("RAZORPAY_WEBHOOK_SECRET")
    return bool(s) and _same(hmac.new(s.encode(), raw, hashlib.sha256).hexdigest(), sig or "")

def fund_account(user_id, name, email, phone, upi, cache):
    """Contact and fund account are created once per person and UPI id."""
    if cache and cache["upi"] == upi: return cache["fa_id"], cache["contact_id"]
    contact = cache["contact_id"] if cache else call("POST", "/v1/contacts", {"name": name[:50], "email": email, "contact": phone or "", "type": "vendor", "reference_id": "wh-u%d" % user_id})["id"]
    fa = call("POST", "/v1/fund_accounts", {"contact_id": contact, "account_type": "vpa", "vpa": {"address": upi}})["id"]
    return fa, contact

def create_payout(payout_id, fa_id, amount_paise):
    """The idempotency key means asking twice never pays twice."""
    return call("POST", "/v1/payouts", {"account_number": cfg("RAZORPAYX_ACCOUNT"), "fund_account_id": fa_id, "amount": amount_paise, "currency": "INR", "mode": "UPI",
        "purpose": "payout", "reference_id": "wh-payout-%d" % payout_id, "narration": "WorkHub"}, {"X-Payout-Idempotency": "wh-payout-%d" % payout_id})
