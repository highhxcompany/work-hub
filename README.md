# WorkHub

A separate app (not part of RiceHub) where **companies post work** and **workers and developers do it and get paid per job**.
Python standard library only. No build step. One login system, three kinds of people.

## Run
    python3 server.py --seed        # demo data, http://127.0.0.1:8100
    python3 -m unittest discover -s tests
Quick demo login: name `manish`, password `1234` (company + admin, demo database only). Other demo logins (password `demo1234`): company@demo.com, worker@demo.com, dev@demo.com, admin@demo.com
Set `WORKHUB_DEV_TOPUP=1` to let companies add test money themselves. **Never in production.**

## How it works
- **Company** posts a job with the pay. The pay is held from their wallet straight away.
- **Worker (field jobs)**: takes a job (first come), does it, sends a note and a photo as proof.
- **Developer (tech projects)**: applies with a price and message; the company hires one; the developer sends a link to the work.
- Company **approves** and the person is paid into their wallet minus a service fee (`WORKHUB_FEE_PCT`, default 10%, shown before they accept).
  Or the company asks for a fix (2 times). After that it goes to admin, who pays the worker or refunds the company.
- Worker withdraws to **UPI**. Admin marks the withdrawal paid after sending the money.

## Safety rules built in
- Pay is held before anyone starts, so workers know the money exists.
- Company silent for 72 hours after proof, so the worker is paid automatically.
- Nobody takes the job in time, so it expires and the money returns to the company.
- Worker takes a job and goes silent past the deadline plus 24 hours, so it reopens for others and the worker gets a strike.
- A worker can hold 3 jobs at once. Every money step runs in a database transaction. Replies are sent only after saving.
- Passwords PBKDF2, HttpOnly cookies, CSRF header, login rate limit, strict CSP, photos checked and size-limited.

## Alerts, ID check, chat, near me, price guide
- **Alerts.** In-app always (Alerts page, unread count). WhatsApp/SMS go through *your* sender: set `WORKHUB_MSG_WEBHOOK` to an https URL that accepts `{"to": "+91…", "text": "…"}` (Twilio/Gupshup/Meta wrapper). Without it, messages are only printed in the server log. Events: new job near you (within 25 km, or same city; developers by skill), job taken, proof sent, paid, fix needed, withdrawal sent, ID decision, new message. Max 5 new-job WhatsApps per person per day. People can switch alerts off in their profile.
- **ID check.** Workers send the last 4 characters of an ID (Aadhaar/PAN/voter/licence), a photo of it and a selfie. Admin approves in the Admin page. The full ID number is never stored. ID photo: admin only. Selfie: admin, and a company that has that worker on a job (to recognise them at handover). Field jobs paying Rs 300 or more need a verified worker (`WORKHUB_ID_REQUIRED_ABOVE`, set 0 for all jobs, a large number for none). This is a manual review, not an automatic government check.
- **Chat and call.** Each job has a private thread between the company and one person (a question before taking a job, then the job itself). Phone numbers are shown only between the company and the person on an active job, with a Call button.
- **Near me.** Jobs get a spot from the company's GPS or from a built-in table of ~60 Indian city centres (no map service needed). Workers tap "Jobs near me" (their location is only used when they tap, saved to about 1 km if they choose) and see distance, a "far" tag beyond 15 km, and a radius filter. Exact job spots are never shown.
- **Price guide.** Companies pick a job type (delivery, loading, packing, helper, website, app, fix, data) and quantity; the form shows a suggested range and warns when pay is low. **The starting numbers are my estimates** (see `CATS` in `core.py`). Once 5 jobs of a type are paid, the guide shows what they really paid; change the estimates to match your area.

## Payments, payouts, ratings, live location, phone app
- **Adding money (Razorpay).** Set `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`. Companies pay by UPI/card in Razorpay Checkout. The wallet is credited only after a verified signature (browser) or a signed webhook, once per order, and only if the amount matches. Point the Razorpay webhook to `https://YOUR-DOMAIN/api/webhooks/razorpay` for `payment.captured`/`order.paid` and `payout.*`. When Razorpay is on, the test-money shortcut is disabled.
- **Automatic payouts (RazorpayX).** Also set `RAZORPAYX_ACCOUNT` (your RazorpayX account number). Withdrawals then go to the worker's UPI automatically (idempotent, so never twice) and finish through webhooks (processed, failed and reversed money returns to the wallet). If Razorpay keeps refusing one, it falls back to the admin's manual list. Without `RAZORPAYX_ACCOUNT`, admin pays by hand. Earnings can be withdrawn after `WORKHUB_PAYOUT_HOLD_HOURS` (default 24). Companies cannot withdraw; support refunds unused money.
- **Ratings.** Both sides rate each finished job once (no edits). Public profile page shows stars, reviews, jobs done, on-time % (after 3 jobs) and ID-verified.
- **Live location.** The worker opts in per job; while the page is open it sends a point every 15 s. The company sees a map, distance and a rough ETA (25 km/h assumed). Stops at submit; points are deleted when work is handed in. Field jobs only. For street maps set `WORKHUB_TILE_URL` (for example `https://tile.openstreetmap.org/{z}/{x}/{y}.png`; OpenStreetMap's free servers are for light use only, so use a paid tile service such as MapTiler or Stadia for real traffic). Without it you get a plain grid with pins.
- **Phone alerts and app.** Installable (PWA), web push alerts (own VAPID keys, no libraries), update banner, Android app recipe in `ANDROID.md`.
- Other env vars: `WORKHUB_TRUST_PROXY=1` (behind a proxy), `WORKHUB_HTTPS=1` (secure cookies), `WORKHUB_FEE_PCT`, `WORKHUB_ID_REQUIRED_ABOVE`, `WORKHUB_MSG_WEBHOOK`, `WORKHUB_PUSH_CONTACT`, `PORT`, `WORKHUB_DB`.

## Connect to RiceHub (or anything) later
Companies get an API key (Wallet page). `POST /api/v1/jobs` with header `X-Api-Key` and JSON
`{kind, title, descr, pay, city, due_hours, ref, webhook_url}`. `ref` is your own id (e.g. the RiceHub order).
`GET /api/v1/jobs/<id>` shows status. When the job is approved, WorkHub calls `webhook_url` (https, public address only; retried up to 6 times).
Nothing in RiceHub needs changing until you decide to use it.

## Not done / honest limits
- **Razorpay was tested only against a fake local Razorpay server** (signatures, amounts, replays, webhooks, idempotency). Not against the real service: do a Rs 100 test payment and a Rs 100 payout in Razorpay test mode first. RazorpayX also needs its own approval and funded account.
- A payout stuck in "processing" with no webhook needs a manual check in the RazorpayX dashboard.
- Live location works only while the page is open. Real background tracking needs a native app.
- No automatic ID verification (manual review only), no Play Store app file built here (recipe in ANDROID.md). WhatsApp/SMS sending needs your own provider (see above) and was tested only against a fake local receiver. The site works on phones and can be added to the home screen.
- Tested here with automated tests and Chromium only; live payments, real phones and Safari/Firefox were not tested.
- Money logic was self-reviewed and stress-tested (races, replays) but NOT checked by an independent person: my reviewer helper was cut off by a usage limit. Get a developer or security reviewer to read `core.py`, `rzp.py` and `server.py` before real money moves.
- For many users move SQLite to PostgreSQL and put the server behind HTTPS (nginx/Caddy). Set `WORKHUB_HTTPS=1` so cookies are Secure.
