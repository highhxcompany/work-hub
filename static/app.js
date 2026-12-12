(() => {
"use strict";
const $app = document.getElementById("app"), $nav = document.getElementById("nav"), $toast = document.getElementById("toast");
let ME = null, CFG = { fee_pct: 10, dev_topup: false };

// ---- helpers ----
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (k === "class") e.className = v; else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
}
const rs = p => "Rs " + (p / 100).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const when = t => new Date(t * 1000).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const left = t => { const s = t - Date.now() / 1000; if (s <= 0) return "overdue"; const hh = Math.floor(s / 3600); return hh >= 48 ? Math.floor(hh / 24) + " days left" : hh + " h left"; };
function toast(m) { $toast.textContent = m; $toast.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => $toast.classList.remove("show"), 3200); }
async function api(method, url, body) {
  const r = await fetch(url, { method, headers: { "Content-Type": "application/json", "X-Requested-With": "workhub" }, body: body ? JSON.stringify(body) : undefined, credentials: "same-origin" });
  let d = {}; try { d = await r.json(); } catch (e) {}
  if (!r.ok) { const er = new Error(d.error || "Something went wrong"); er.status = r.status; throw er; }
  return d;
}
const get = u => api("GET", u), post = (u, b) => api("POST", u, b || {});
function show(...n) { $app.replaceChildren(...n.filter(x => x != null && x !== false)); window.scrollTo(0, 0); }
function go(p) { location.hash = p; }
// run an action from a button: disable, call, report
function doing(btn, fn) {
  return async () => { btn.disabled = true; try { await fn(); } catch (e) { toast(e.message); if (e.status === 401) { ME = null; nav(); go("#/login"); } } finally { btn.disabled = false; } };
}
function act(label, fn, cls) { const b = h("button", { class: "btn " + (cls || ""), type: "button" }, label); b.addEventListener("click", doing(b, fn)); return b; }
function field(label, input) { return h("div", null, h("label", null, label), input); }

const STATUS = { open: ["Open", ""], assigned: ["In progress", "tech"], submitted: ["Waiting for approval", "field"], approved: ["Paid", "ok"], disputed: ["With support", "bad"], cancelled: ["Cancelled", "bad"], expired: ["Expired", "bad"], refunded: ["Refunded", "bad"] };
const kindTag = k => h("span", { class: "tag " + k }, k === "field" ? "Field work" : "Tech project");

function nav() {
  const items = [["#/jobs", "Find work"]];
  if (ME) {
    if (ME.role === "company") items.push(["#/post", "Post work"]);
    items.push(["#/my", ME.role === "company" ? "My jobs" : "My work"], ["#/wallet", ME.role === "company" ? "Wallet" : "Earnings"]);
    if (ME.is_admin) items.push(["#/admin", "Admin"]);
    items.push(["#/alerts", "Alerts" + (ME.unread ? " (" + ME.unread + ")" : "")], ["#/profile", ME.name.split(" ")[0]]);
  } else items.push(["#/login", "Log in"], ["#/signup", "Sign up"]);
  const cur = location.hash.split("?")[0];
  $nav.replaceChildren(...items.map(([href, t]) => h("a", { href, class: cur === href ? "on" : "" }, t)));
}

// ---- location (only when the person taps "near me"; never automatic) ----
function getPos() {
  return new Promise((res, rej) => {
    if (!navigator.geolocation) return rej(new Error("Location is not available on this device"));
    navigator.geolocation.getCurrentPosition(p => res({ lat: p.coords.latitude, lng: p.coords.longitude }), () => rej(new Error("Allow location, or type your city instead")), { timeout: 10000, maximumAge: 300000 });
  });
}
const saved = () => { try { return JSON.parse(sessionStorage.getItem("pos") || "null"); } catch (e) { return null; } };

// ---- cards ----
function jobCard(j) {
  const st = STATUS[j.status] || [j.status, ""];
  return h("a", { class: "card job", href: "#/job/" + j.id },
    h("div", { class: "row" }, kindTag(j.kind), j.status !== "open" ? h("span", { class: "tag " + st[1] }, st[0]) : h("span", { class: "muted" }, left(j.expires_at))),
    h("h3", null, j.title),
    h("div", { class: "row" }, h("span", { class: "pay" }, rs(j.pay)), h("span", { class: "muted" }, [j.city, j.company.name].filter(Boolean).join(" · "))),
    j.distance_km != null ? h("div", { class: "row" }, h("span", { class: "tag " + (j.far ? "bad" : "ok") }, j.distance_km + " km away" + (j.far ? " · far" : ""))) : null,
    j.need_id && ME && ME.role === "worker" && !ME.verified ? h("div", { class: "muted" }, "ID check needed") : null);
}

// ---- pages ----
async function home() {
  const jobs = (await get("/api/jobs")).jobs.slice(0, 6);
  show(h("section", { class: "hero" }, h("h1", null, "Work that gets done. Pay that arrives."),
    h("p", null, "Companies post a job with the pay held safely. Workers and developers do it, send proof, and get paid when it is approved."),
    h("div", { class: "row u-start" },
      h("a", { class: "btn", href: ME ? "#/jobs" : "#/signup" }, "I want work"), h("a", { class: "btn alt", href: ME ? "#/post" : "#/signup" }, "I need work done"))),
    h("div", { class: "two" },
      h("div", { class: "card" }, h("h2", null, "Workers"), h("ol", { class: "steps" }, h("li", null, "Pick a nearby job"), h("li", null, "Do it and send a photo as proof"), h("li", null, "Get paid to your UPI"))),
      h("div", { class: "card" }, h("h2", null, "Developers"), h("ol", { class: "steps" }, h("li", null, "Apply with your price"), h("li", null, "Get hired and build it"), h("li", null, "Send the link and get paid")))),
    h("h2", null, "Latest jobs"), h("div", { class: "grid" }, jobs.length ? jobs.map(jobCard) : h("p", { class: "muted" }, "No open jobs yet.")),
    h("p", null, h("a", { href: "#/jobs" }, "See all jobs →")));
}

async function jobs(qs) {
  const p = new URLSearchParams(qs || ""), kind = p.get("kind") || "", city = p.get("city") || "";
  const pos = saved(), radius = p.get("radius") || "";
  const q = { kind, city }; if (pos) { q.lat = pos.lat; q.lng = pos.lng; if (radius) q.radius = radius; } else if (city) { q.near = city; if (radius) q.radius = radius; }
  const d = await get("/api/jobs?" + new URLSearchParams(q));
  const tab = (k, t) => h("a", { href: "#/jobs?" + new URLSearchParams({ kind: k, city }), class: kind === k ? "on" : "" }, t);
  const ci = h("input", { type: "search", placeholder: "Your city", value: city, "aria-label": "City" });
  ci.addEventListener("change", () => { sessionStorage.removeItem("pos"); go("#/jobs?" + new URLSearchParams({ kind, city: ci.value.trim(), radius })); });
  const rad = h("select", { "aria-label": "Distance" }, ...[["", "Any distance"], ["5", "Within 5 km"], ["15", "Within 15 km"], ["30", "Within 30 km"]].map(([v, t]) => h("option", { value: v, selected: v === radius }, t)));
  rad.addEventListener("change", () => go("#/jobs?" + new URLSearchParams({ kind, city, radius: rad.value })));
  const near = act(pos ? "Using your location ✓" : "📍 Jobs near me", async () => { const g = await getPos(); sessionStorage.setItem("pos", JSON.stringify({ lat: g.lat, lng: g.lng })); if (ME) api("PUT", "/api/me", { name: ME.name, phone: ME.phone || "", city: ME.city || "", skills: ME.skills || "", bio: ME.bio || "", lat: g.lat, lng: g.lng }).catch(() => {}); go("#/jobs?" + new URLSearchParams({ kind, city: "", radius: radius || "15" })); route(); }, pos ? "" : "alt");
  show(h("h1", null, "Find work"), h("div", { class: "tabs" }, tab("", "All"), tab("field", "Field work"), tab("tech", "Tech projects")),
    h("div", { class: "two" }, ci, rad), h("div", { class: "u-mt8" }, near, pos ? [" ", act("Clear", async () => { sessionStorage.removeItem("pos"); route(); }, "alt")] : null),
    h("div", { class: "grid u-mt12" }, d.jobs.length ? d.jobs.map(jobCard) : h("p", { class: "muted" }, "No jobs match. Try another city or check back soon.")));
}

function authPage(mode, qs) {
  const role = new URLSearchParams(qs || "").get("role") || "worker";
  const err = h("div", { class: "err", role: "alert" });
  const f = h("form", { class: "box card" });
  const roleSel = h("select", null, ...[["worker", "Worker – do field jobs"], ["developer", "Developer – tech projects"], ["company", "Company – post work"]].map(([v, t]) => h("option", { value: v, selected: v === role }, t)));
  const name = h("input", { autocomplete: "name", required: true }), email = h("input", { type: mode === "signup" ? "email" : "text", inputmode: "email", autocapitalize: "none", autocomplete: mode === "signup" ? "email" : "username", required: true }),
    pw = h("input", { type: "password", autocomplete: mode === "signup" ? "new-password" : "current-password", required: true, minlength: mode === "signup" ? 8 : 1 }),
    phone = h("input", { type: "tel", inputmode: "numeric", autocomplete: "tel" }), city = h("input", { autocomplete: "address-level2" }), skills = h("input", { placeholder: "e.g. driving, packing, python" });
  const btn = h("button", { class: "btn", type: "submit" }, mode === "signup" ? "Create account" : "Log in");
  f.append(mode === "signup" ? [field("I am a", roleSel), field("Your name", name)] : [], field("Email", email), field("Password" + (mode === "signup" ? " (8+ characters)" : ""), pw),
    mode === "signup" ? [field("Mobile number", phone), field("City", city), field("Skills (optional)", skills)] : [], err, btn);
  f.addEventListener("submit", async e => {
    e.preventDefault(); err.textContent = ""; btn.disabled = true;
    try {
      const body = { email: email.value, password: pw.value };
      if (mode === "signup") Object.assign(body, { role: roleSel.value, name: name.value, phone: phone.value, city: city.value, skills: skills.value });
      const d = await post("/api/" + mode, body); ME = d; nav(); go(ME.role === "company" ? "#/post" : "#/jobs");
    } catch (x) { err.textContent = x.message; } finally { btn.disabled = false; }
  });
  show(h("h1", null, mode === "signup" ? "Create your account" : "Welcome back"), f,
    h("p", { class: "muted" }, mode === "signup" ? ["Already have an account? ", h("a", { href: "#/login" }, "Log in")] : ["New here? ", h("a", { href: "#/signup" }, "Sign up free")]));
}

async function jobPage(id) {
  const j = await get("/api/jobs/" + id), box = h("div", { class: "list" });
  const isCo = ME && ME.id === j.company.id, isWk = ME && j.worker_id === ME.id, st = STATUS[j.status] || [j.status, ""];
  const reload = () => jobPage(id);
  const head = h("div", { class: "card" }, h("div", { class: "row" }, kindTag(j.kind), h("span", { class: "tag " + st[1] }, st[0])), h("h1", null, j.title),
    h("div", { class: "row" }, h("span", { class: "pay" }, rs(j.pay)), h("span", { class: "muted" }, j.city ? j.city + " · " : "", h("a", { href: "#/u/" + j.company.id }, j.company.name + (j.company.rating.avg ? " ★" + j.company.rating.avg : "")))),
    j.distance_km != null ? h("p", null, h("span", { class: "tag " + (j.far ? "bad" : "ok") }, j.distance_km + " km from you"), j.far ? " This is far. Check you can reach it in time." : "") : null,
    j.status === "open" && !isCo ? h("p", { class: "muted" }, "You receive " + rs(j.you_get) + " after the " + j.fee_pct + "% service fee. The pay is already held for this job.") : null,
    h("p", { class: "u-pre" }, j.descr || ""), j.skills ? h("p", { class: "muted" }, "Skills: " + j.skills) : null,
    j.due_hours && j.status === "open" ? h("p", { class: "muted" }, "Time to finish once taken: " + (j.due_hours >= 48 ? Math.round(j.due_hours / 24) + " days" : j.due_hours + " hours")) : null);
  box.append(head);

  // proof
  if ((isCo || isWk || (ME && ME.is_admin)) && j.status !== "open" && (j.note || j.link)) {
    box.append(h("div", { class: "card" }, h("h2", null, "Submitted work"), h("p", { class: "u-pre" }, j.note), j.link ? h("p", null, h("a", { href: j.link, target: "_blank", rel: "noopener noreferrer" }, j.link)) : null,
      j.has_photo ? h("img", { class: "proof", src: "/api/jobs/" + id + "/photo", alt: "Proof photo" }) : null));
  }
  if (j.reject_reason && j.status !== "approved") box.append(h("div", { class: "card" }, h("b", null, "Fix requested: "), j.reject_reason));

  // actions by role
  if (!ME) box.append(h("a", { class: "btn", href: "#/signup" }, "Sign up to take this job"));
  else if (j.status === "open") {
    if (ME.role === "worker" && j.kind === "field") {
      if (j.need_id && !ME.verified) box.append(h("div", { class: "card warn" }, h("b", null, "ID check needed. "), "Companies hand over goods, so every worker is checked once. It takes about 2 minutes. ", h("a", { href: "#/verify" }, "Verify my ID")));
      box.append(act("Take this job", async () => {
        try { await post("/api/jobs/" + id + "/claim"); toast("It's yours. Finish it on time."); reload(); }
        catch (e) { if (/Verify your ID/.test(e.message)) { toast(e.message); go("#/verify"); } else throw e; }
      }));
    }
    else if (ME.role === "developer" && j.kind === "tech") {
      if (j.my_application) box.append(h("div", { class: "card" }, "You applied for " + rs(j.my_application.price) + ". Status: " + j.my_application.status));
      else {
        const price = h("input", { type: "number", inputmode: "decimal", min: 50, max: j.pay / 100, value: j.pay / 100 }), msg = h("textarea", { placeholder: "Why you? Show similar work." });
        box.append(h("div", { class: "card" }, h("h2", null, "Apply"), field("Your price (Rs, up to " + j.pay / 100 + ")", price), field("Message", msg),
          h("p", { class: "muted" }, "You'd receive " + rs(Math.round(price.value * 100) - Math.floor(Math.round(price.value * 100) * j.fee_pct / 100)) + " at this price."),
          act("Send application", async () => { await post("/api/jobs/" + id + "/apply", { price: price.value, msg: msg.value }); toast("Application sent"); reload(); })));
      }
    } else if (!isCo) box.append(h("p", { class: "muted" }, ME.role === "company" ? "Companies can't take jobs." : "This job is for " + (j.kind === "field" ? "workers" : "developers") + "."));
    if (isCo) {
      if (j.applications) box.append(h("div", { class: "card" }, h("h2", null, "Applications (" + j.applications.length + ")"), ...j.applications.map(a =>
        h("div", { class: "u-app" }, h("div", { class: "row" }, h("a", { href: "#/u/" + a.dev.id }, h("b", null, a.dev.name), " " + trust(a.dev)), h("span", { class: "pay" }, rs(a.price))),
          h("p", { class: "u-pre" }, a.msg), a.dev.skills ? h("p", { class: "muted" }, a.dev.skills) : null,
          a.status === "pending" ? act("Hire " + a.dev.name, async () => { await post("/api/jobs/" + id + "/hire", { app_id: a.id }); toast("Hired"); reload(); }) : null))));
      box.append(act("Cancel and get money back", async () => { if (confirm("Cancel this job?")) { await post("/api/jobs/" + id + "/cancel"); toast("Cancelled. Money returned to wallet."); go("#/my"); } }, "alt"));
    }
  } else if (isWk && j.status === "assigned") {
    box.append(h("p", { class: "muted" }, "Finish " + left(j.due_at) + ". Contact: " + (j.company.phone || "chat not needed")));
    const note = h("textarea", { placeholder: "What did you do?" }), link = h("input", { type: "url", placeholder: "https://…" }), file = h("input", { type: "file", accept: "image/*" });
    box.append(h("div", { class: "card" }, h("h2", null, "Send your work"), field("Note", note), j.kind === "tech" ? field("Link to your work", link) : field("Photo proof", file),
      act("Submit for approval", async () => {
        const body = { note: note.value, link: link.value };
        if (file.files[0]) body.photo = await shrink(file.files[0]);
        await post("/api/jobs/" + id + "/submit", body); toast("Sent. You'll be paid when it's approved."); reload();
      })), act("I can't do this job", async () => { if (confirm("Give this job back?")) { await post("/api/jobs/" + id + "/abandon"); go("#/jobs"); } }, "alt"));
  } else if (isCo && j.status === "submitted") {
    const why = h("textarea", { placeholder: "What should be fixed?" }), stars = h("select", null, ...[5, 4, 3, 2, 1].map(n => h("option", { value: n }, "★".repeat(n))));
    box.append(h("div", { class: "card" }, h("h2", null, "Review"), field("Rating", stars),
      h("div", { class: "row" }, act("Approve and pay " + rs(j.pay_final || j.pay), async () => { await post("/api/jobs/" + id + "/approve", { stars: stars.value }); toast("Paid"); reload(); }),
        h("span", { class: "muted" }, "Auto-pays in 3 days if you do nothing")), field("Or ask for a fix", why),
      act("Ask for fix", async () => { await post("/api/jobs/" + id + "/reject", { reason: why.value }); toast("Sent back"); reload(); }, "alt")));
  } else if (j.status === "approved") box.append(h("p", null, h("span", { class: "tag ok" }, "Completed and paid")));
  if (j.can_rate) {
    const stars = h("select", { "aria-label": "Stars" }, ...[5, 4, 3, 2, 1].map(n => h("option", { value: n }, "★".repeat(n)))), txt = h("input", { placeholder: "A few words (optional)", maxlength: 300 });
    box.append(h("div", { class: "card" }, h("h2", null, isCo ? "Rate the worker" : "Rate the company"), stars, h("div", { class: "u-mt8" }, txt), h("div", { class: "u-mt8" }, act("Send rating", async () => { await post("/api/jobs/" + id + "/review", { stars: stars.value, text: txt.value }); toast("Thanks for rating"); reload(); }))));
  }
  // handover helpers: call, see who is coming, chat
  const other = isCo ? j.worker : isWk ? { name: j.company.name, phone: j.company.phone } : null;
  if (other && other.phone && ["assigned", "submitted", "disputed"].includes(j.status)) {
    const row = h("div", { class: "card" }, h("div", { class: "row" }, isCo ? h("span", null, h("a", { href: "#/u/" + j.worker.id }, h("b", null, other.name)), h("div", { class: "muted" }, trust(j.worker))) : h("b", null, other.name), h("a", { class: "btn", href: "tel:" + other.phone }, "📞 Call " + other.phone)));
    if (isCo && j.worker.verified) row.append(h("p", { class: "muted" }, "✓ ID verified. Check that the person who arrives looks like this photo."), h("img", { class: "selfie", src: "/api/kyc/" + j.worker_id + "/selfie", alt: "Photo of " + j.worker.name, onerror: e => e.target.remove() }));
    else if (isCo) row.append(h("p", { class: "muted" }, "This person's ID is not verified."));
    box.append(row);
  }
  if (isCo && j.status === "assigned" && j.kind === "field") box.append(trackView(id));
  if (isWk && j.status === "assigned" && j.kind === "field") box.append(shareView(id, j.spot));
  if (ME && !isCo && ME.role !== "company" && (j.status === "open" || isWk)) box.append(h("h2", null, "Message the company"), chatBox(id, null));
  if (isCo) { const th = (await get("/api/jobs/" + id + "/threads")).threads; if (th.length) box.append(h("h2", null, "Messages"), chatPicker(id, th)); }
  show(h("p", null, h("a", { href: "#/jobs" }, "← All jobs")), box);
}

// ---- live map (tiles only if you set WORKHUB_TILE_URL; otherwise a plain grid) ----
const MW = 640, MH = 300;
const wpx = (lat, lng, z) => { const n = 256 * Math.pow(2, z), r = lat * Math.PI / 180; return [(lng + 180) / 360 * n, (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2 * n]; };
function mapView(pins, trail) {
  const el = h("div", { class: "map" }), pts = pins.map(p => [p.lat, p.lng]).concat(trail || []);
  let z = pts.length > 1 ? 17 : 15;
  for (; z > 2; z--) { const px = pts.map(p => wpx(p[0], p[1], z)), xs = px.map(p => p[0]), ys = px.map(p => p[1]); if (Math.max(...xs) - Math.min(...xs) <= MW * 0.6 && Math.max(...ys) - Math.min(...ys) <= MH * 0.6) break; }
  const px = pts.map(p => wpx(p[0], p[1], z)), xs = px.map(p => p[0]), ys = px.map(p => p[1]);
  const cx = (Math.min(...xs) + Math.max(...xs)) / 2, cy = (Math.min(...ys) + Math.max(...ys)) / 2, ox = cx - MW / 2, oy = cy - MH / 2, n = Math.pow(2, z);
  if (CFG.tiles) {
    for (let tx = Math.floor(ox / 256); tx <= Math.floor((ox + MW) / 256); tx++) for (let ty = Math.floor(oy / 256); ty <= Math.floor((oy + MH) / 256); ty++) {
      if (ty < 0 || ty >= n) continue;
      el.append(h("img", { class: "tile", alt: "", draggable: "false", src: CFG.tiles.replace("{z}", z).replace("{x}", ((tx % n) + n) % n).replace("{y}", ty) }));
      const im = el.lastChild; im.style.left = ((tx * 256 - ox) / MW * 100) + "%"; im.style.top = ((ty * 256 - oy) / MH * 100) + "%"; im.style.width = (256 / MW * 100) + "%"; im.style.height = (256 / MH * 100) + "%";
    }
    el.append(h("span", { class: "attr" }, "© OpenStreetMap contributors"));
  }
  if (trail && trail.length > 1) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", "0 0 " + MW + " " + MH); svg.setAttribute("class", "trail");
    const pl = document.createElementNS("http://www.w3.org/2000/svg", "polyline"); pl.setAttribute("points", trail.map(t => { const q = wpx(t[0], t[1], z); return (q[0] - ox).toFixed(1) + "," + (q[1] - oy).toFixed(1); }).join(" ")); svg.append(pl); el.append(svg);
  }
  for (const p of pins) { const q = wpx(p.lat, p.lng, z), d = h("div", { class: "pin " + p.cls, title: p.label }); d.style.left = ((q[0] - ox) / MW * 100) + "%"; d.style.top = ((q[1] - oy) / MH * 100) + "%"; d.append(h("span", null, p.label)); el.append(d); }
  return el;
}
const ago = s => s < 60 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago";
function trackView(jid) {   // company side: where is my worker
  const box = h("div", { class: "card" }, h("p", { class: "muted" }, "Checking location…")), load = async () => {
    try {
      const d = await get("/api/jobs/" + jid + "/location");
      if (!d.sharing) { box.replaceChildren(h("b", null, "📍 Live location"), h("p", { class: "muted" }, d.lat ? "Last seen " + ago(d.age_s) + ". The worker is not sharing right now." : "The worker has not turned on location sharing. You can ask in chat or call.")); return; }
      const pins = [{ lat: d.lat, lng: d.lng, cls: "wk", label: "Worker" }]; if (d.spot) pins.push({ lat: d.spot.lat, lng: d.spot.lng, cls: "sp", label: "Job spot" });
      box.replaceChildren(h("div", { class: "row" }, h("b", null, "📍 Live location"), h("span", { class: "tag ok" }, "Updated " + ago(d.age_s))), mapView(pins, d.trail),
        d.to_spot_km != null ? h("p", null, d.to_spot_km + " km from the job spot · about " + d.eta_min + " min") : null,
        h("a", { class: "btn alt", target: "_blank", rel: "noopener noreferrer", href: "https://www.google.com/maps?q=" + d.lat + "," + d.lng }, "Open in Maps"));
    } catch (e) { box.replaceChildren(h("p", { class: "muted" }, e.message)); }
  };
  load(); const t = setInterval(() => { if (!document.body.contains(box)) clearInterval(t); else if (!document.hidden) load(); }, 15000);
  return box;
}
function shareView(jid, spot) {   // worker side: opt in to share while on the job
  let watch = null, last = 0, sent = null; const status = h("p", { class: "muted" }, "Off. The company cannot see where you are.");
  const stop = () => { if (watch != null) navigator.geolocation.clearWatch(watch); watch = null; try { sessionStorage.removeItem("share" + jid); } catch (e) {} status.textContent = "Off. The company cannot see where you are."; btn.textContent = "Share my live location"; };
  const start = () => {
    if (!navigator.geolocation) { toast("Location is not available on this device"); return; }
    watch = navigator.geolocation.watchPosition(p => { const t = Date.now(); if (t - last < 15000) return; last = t; post("/api/jobs/" + jid + "/location", { lat: p.coords.latitude, lng: p.coords.longitude, acc: p.coords.accuracy }).then(() => { sent = new Date(); status.textContent = "Sharing with the company ✓ Last sent " + sent.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" }) + ". Keep this page open."; }).catch(e => { status.textContent = e.message; }); },
      () => { toast("Allow location to share it"); stop(); }, { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 });
    try { sessionStorage.setItem("share" + jid, "1"); } catch (e) {} btn.textContent = "Stop sharing"; status.textContent = "Starting…";
  };
  const btn = h("button", { class: "btn alt", type: "button" }, "Share my live location"); btn.addEventListener("click", () => watch == null ? start() : stop());
  const box = h("div", { class: "card" }, h("b", null, "📍 Share your location (optional)"), h("p", { class: "muted" }, "Lets the company see you are on the way. Only while this job is in progress, and only while this page is open."), btn, " ",
    spot ? h("a", { class: "btn alt", target: "_blank", rel: "noopener noreferrer", href: "https://www.google.com/maps/dir/?api=1&destination=" + spot.lat + "," + spot.lng }, "Navigate to job spot") : null, status);
  const t = setInterval(() => { if (!document.body.contains(box)) { clearInterval(t); if (watch != null) navigator.geolocation.clearWatch(watch); } }, 3000);
  try { if (sessionStorage.getItem("share" + jid)) start(); } catch (e) {}
  return box;
}

function chatBox(jid, withId) {
  const list = h("div", { class: "chat" }), inp = h("input", { placeholder: "Write a message", maxlength: 500, "aria-label": "Message" });
  const load = async () => { try { const d = await get("/api/jobs/" + jid + "/messages" + (withId ? "?with=" + withId : "")); list.replaceChildren(...(d.messages.length ? d.messages.map(m => h("div", { class: "msg " + (m.from_id === ME.id ? "me" : "") }, h("div", null, m.body), h("small", null, when(m.ts)))) : [h("p", { class: "muted" }, "No messages yet.")])); list.scrollTop = list.scrollHeight; } catch (e) {} };
  const btn = act("Send", async () => { const t = inp.value.trim(); if (!t) return; await post("/api/jobs/" + jid + "/messages", { body: t, with: withId }); inp.value = ""; load(); });
  inp.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); btn.click(); } });
  const box = h("div", { class: "card" }, list, h("div", { class: "row chatrow" }, inp, btn));
  load(); const t = setInterval(() => { if (!document.body.contains(box)) clearInterval(t); else if (!document.hidden) load(); }, 8000);
  return box;
}
function chatPicker(jid, th) {
  const holder = h("div"), sel = h("select", { "aria-label": "Conversation" }, ...th.map(t => h("option", { value: t.id }, t.name + (t.assigned ? " (on this job)" : "") + (t.unread ? " · " + t.unread + " new" : ""))));
  const open = () => holder.replaceChildren(chatBox(jid, Number(sel.value))); sel.addEventListener("change", open); open();
  return h("div", null, sel, h("div", { class: "u-mt8" }, holder));
}

const trust = u => [u.verified ? "ID ✓" : null, u.rating && u.rating.avg ? "★" + u.rating.avg + " (" + u.rating.count + ")" : "New", u.jobs_done + " jobs", u.on_time != null ? u.on_time + "% on time" : null].filter(Boolean).join(" · ");
async function userPage(id) {
  const u = await get("/api/users/" + id);
  show(h("h1", null, u.name), h("p", { class: "muted" }, (u.role === "company" ? "Company" : u.role === "developer" ? "Developer" : "Worker") + (u.city ? " · " + u.city : "") + " · member since " + u.member_since),
    h("div", { class: "card" }, h("div", { class: "big" }, u.rating.avg ? "★ " + u.rating.avg : "No ratings yet"), h("p", { class: "muted" }, trust(u)), u.skills ? h("p", null, "Skills: " + u.skills) : null, u.bio ? h("p", { class: "u-pre" }, u.bio) : null),
    h("h2", null, "Reviews"), u.reviews.length ? h("div", { class: "list" }, u.reviews.map(r => h("div", { class: "card" }, h("b", null, "★".repeat(r.stars)), r.text ? h("p", null, r.text) : null, h("small", { class: "muted" }, r.by + " · " + r.title + " · " + when(r.ts))))) : h("p", { class: "muted" }, "No reviews yet."));
}

async function alertsPage() {
  const d = await get("/api/notifications"); ME.unread = 0; nav();
  show(h("h1", null, "Alerts"), d.notes.length ? h("div", { class: "list" }, d.notes.map(n => h("a", { class: "card job", href: n.link || "#/alerts" }, h("div", null, n.text), h("small", { class: "muted" }, when(n.ts))))) : h("p", { class: "muted" }, "Nothing yet. New jobs near you and payment updates will show here."),
    ME.phone ? h("p", { class: "muted" }, "We also send these to WhatsApp/SMS on " + ME.phone + ". Change this in your profile.") : h("p", { class: "muted" }, ["Add your mobile number in your ", h("a", { href: "#/profile" }, "profile"), " to get alerts on WhatsApp."]));
}

async function verifyPage() {
  const st = await get("/api/kyc"), err = h("div", { class: "err", role: "alert" });
  if (ME.role === "company") return show(h("p", null, "ID check is for workers and developers."));
  if (st.status === "approved") return show(h("h1", null, "ID verified ✓"), h("p", null, "You can take jobs. Companies see a ✓ next to your name."), h("a", { class: "btn", href: "#/jobs" }, "Find work"));
  if (st.status === "pending") return show(h("h1", null, "We are checking your ID"), h("p", { class: "muted" }, "This usually takes a few hours. We'll send you an alert."));
  const type = h("select", null, ...[["aadhaar", "Aadhaar"], ["pan", "PAN card"], ["voter", "Voter ID"], ["driving", "Driving licence"]].map(([v, t]) => h("option", { value: v }, t)));
  const last4 = h("input", { maxlength: 4, placeholder: "Last 4 characters", autocomplete: "off" }), idp = h("input", { type: "file", accept: "image/*" }), sf = h("input", { type: "file", accept: "image/*", capture: "user" });
  show(h("h1", null, "Verify your ID"), st.status === "rejected" ? h("div", { class: "card warn" }, "Not accepted: " + st.reason + ". Please send it again.") : null,
    h("div", { class: "card box" }, h("p", { class: "muted" }, "Companies hand over goods and cash, so they need to know who is coming. We keep only the last 4 characters of your ID number. Your ID photo is seen only by our review team. Companies you work with see your selfie, so they can recognise you."),
      field("ID type", type), field("Last 4 characters of the ID number", last4), field("Photo of the ID (clear, all four corners)", idp), field("Selfie (your face, good light)", sf), err,
      act("Send for checking", async () => {
        err.textContent = "";
        try { if (!idp.files[0] || !sf.files[0]) throw new Error("Add both photos"); await post("/api/kyc", { id_type: type.value, last4: last4.value, id_photo: await shrink(idp.files[0], 1100), selfie: await shrink(sf.files[0], 800) }); toast("Sent"); verifyPage(); }
        catch (e) { err.textContent = e.message; }
      })));
}

// shrink a photo in the browser so uploads stay small and fast
function shrink(file, max) {
  return new Promise((res, rej) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const s = Math.min(1, (max || 1280) / Math.max(img.width, img.height)), c = document.createElement("canvas");
      c.width = Math.round(img.width * s); c.height = Math.round(img.height * s); c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url); res(c.toDataURL("image/jpeg", 0.8));
    };
    img.onerror = () => rej(new Error("Choose a photo (JPG or PNG)")); img.src = url;
  });
}

async function myWork() {
  const d = await get("/api/my/jobs"), groups = [["Needs you", j => ME.role === "company" ? ["submitted", "disputed"].includes(j.status) : j.status === "assigned"], ["Open", j => j.status === "open"],
    ["In progress", j => ME.role === "company" ? j.status === "assigned" : j.status === "submitted"], ["Finished", j => !["open", "assigned", "submitted", "disputed"].includes(j.status)]];
  const out = [h("h1", null, ME.role === "company" ? "My jobs" : "My work")];
  if (ME.role === "company") out.push(h("a", { class: "btn", href: "#/post" }, "+ Post work"));
  for (const [t, f] of groups) { const l = d.jobs.filter(f); if (l.length) out.push(h("h2", null, t + " (" + l.length + ")"), h("div", { class: "grid" }, l.map(jobCard))); }
  if (!d.jobs.length) out.push(h("p", { class: "muted" }, ME.role === "company" ? "Nothing posted yet." : ["Nothing yet. ", h("a", { href: "#/jobs" }, "Find work")]));
  show(...out);
}

async function postPage() {
  if (!ME || ME.role !== "company") return show(h("p", null, "Only companies can post work. ", h("a", { href: "#/signup" }, "Create a company account")));
  const [w, cats] = await Promise.all([get("/api/wallet"), get("/api/price-guide?category=delivery")]), err = h("div", { class: "err", role: "alert" });
  const C = cats.categories;
  const kind = h("select", null, h("option", { value: "field" }, "Field work (delivery, loading, packing)"), h("option", { value: "tech" }, "Tech project (website, app, software)"));
  const cat = h("select"), qty = h("input", { type: "number", min: 1, inputmode: "decimal" }), qtyLabel = h("label", null, "");
  const title = h("input", { required: true, placeholder: "e.g. Deliver 20 bags to a shop" }), descr = h("textarea", { placeholder: "What exactly must be done? What proof do you need?" }),
    pay = h("input", { type: "number", inputmode: "decimal", min: 50, placeholder: "e.g. 500" }), city = h("input", { value: ME.city || "", list: "cities" }), skills = h("input", { placeholder: "optional" });
  const hours = h("input", { type: "number", min: 1, value: 48 }), box = h("div", { class: "card guide" }, "Choose a job type to see a fair price."), qtyWrap = h("div", null, qtyLabel, qty);
  let spot = null;
  const gps = act("📍 Use my location as the job spot", async () => { spot = await getPos(); toast("Location set. Workers will see distance only."); gps.textContent = "📍 Location set ✓"; }, "alt");
  const fill = () => { cat.replaceChildren(h("option", { value: "" }, "Choose type…"), ...Object.entries(C).filter(([k, v]) => v.kind === kind.value).map(([k, v]) => h("option", { value: k }, v.label))); hours.value = kind.value === "field" ? 48 : 336; update(); };
  let seq = 0;
  const update = async () => {
    const my = ++seq, c = cat.value; qtyWrap.hidden = !(c && C[c].kind === "field");
    if (c && C[c].kind === "field") qtyLabel.textContent = "How many " + C[c].unit + "?";
    if (!c) { box.textContent = "Choose a job type to see a fair price."; return; }
    try {
      const g = (await get("/api/price-guide?" + new URLSearchParams({ category: c, qty: qty.value || "1", city: city.value }))).guide; if (my !== seq) return;
      const mine = Math.round(Number(pay.value) * 100) || 0, low = mine && mine < g.low;
      box.replaceChildren(...[h("b", null, "Suggested: " + rs(g.low) + " to " + rs(g.high)), h("div", { class: "muted" }, g.recent ? "Recent paid jobs like this: about " + rs(g.recent.median) + " (" + g.recent.n + " jobs)." : "Starting estimate. It gets better as real jobs finish."),
        low ? h("div", { class: "err" }, "Below the suggested range. Low pay can make workers skip your job.") : null, act("Use " + rs(g.fair), async () => { pay.value = g.fair / 100; update(); }, "alt")].filter(Boolean));
    } catch (e) { box.textContent = e.message; }
  };
  kind.addEventListener("change", fill); cat.addEventListener("change", update); qty.addEventListener("input", update); pay.addEventListener("input", update); city.addEventListener("change", update);
  fill();
  const btn = act("Post job", async () => {
    err.textContent = "";
    try { const r = await post("/api/jobs", { kind: kind.value, category: cat.value, qty: qty.value, title: title.value, descr: descr.value, pay: pay.value, city: city.value, skills: skills.value, due_hours: hours.value, lat: spot && spot.lat, lng: spot && spot.lng }); toast("Job posted. Nearby workers are being alerted."); go("#/job/" + r.id); }
    catch (e) { err.textContent = e.message; if (e.status === 402) err.append(" ", h("a", { href: "#/wallet" }, "Open wallet")); }
  });
  show(h("h1", null, "Post work"), h("div", { class: "card box" }, field("Type", kind), field("Job type", cat), qtyWrap, box, field("Title", title), field("Details", descr), field("Pay for this job (Rs)", pay), field("City", city), gps, field("Hours to finish after taking", hours), field("Skills needed", skills),
    h("p", { class: "muted" }, "Wallet: " + rs(w.balance) + ". The pay is held from your wallet and paid only when you approve."), err, btn), h("datalist", { id: "cities" }, ...["Hyderabad", "Secunderabad", "Pune", "Mumbai", "Delhi", "Bengaluru", "Chennai", "Kolkata", "Vijayawada", "Warangal", "Nizamabad", "Karimnagar"].map(c => h("option", { value: c }))));
}

async function walletPage() {
  const w = await get("/api/wallet"), isCo = ME.role === "company";
  const parts = [h("h1", null, isCo ? "Wallet" : "Earnings"), h("div", { class: "card" }, h("div", { class: "muted" }, "Balance"), h("div", { class: "big" }, rs(w.balance)))];
  if (isCo) {
    if (CFG.pay_online) {
      const a = h("input", { type: "number", min: 100, placeholder: "Amount in Rs", inputmode: "decimal" });
      parts.push(h("div", { class: "card box" }, h("h2", null, "Add money"), a, h("p", { class: "muted" }, "Pay by UPI, card or net banking. Money is added as soon as the payment succeeds."), act("Pay and add", async () => {
        const o = await post("/api/wallet/order", { amount: a.value }); await loadCheckout();
        new Razorpay({ key: o.key, amount: o.amount, currency: "INR", order_id: o.order_id, name: "WorkHub", prefill: { name: o.name, email: o.email }, theme: { color: "#0f766e" },
          handler: async r => { try { await post("/api/wallet/verify", { order_id: r.razorpay_order_id, payment_id: r.razorpay_payment_id, signature: r.razorpay_signature }); toast("Money added"); } catch (e) { toast("Payment received. If the balance does not change in a minute, contact support."); } walletPage(); } }).open();
      })));
    } else if (CFG.dev_topup) { const a = h("input", { type: "number", min: 100, placeholder: "Amount in Rs" }); parts.push(h("div", { class: "card box" }, h("h2", null, "Add money (test mode)"), a, h("div", { class: "u-mt8" }, act("Add", async () => { await post("/api/wallet/topup", { amount: a.value }); toast("Added"); walletPage(); })))); }
    else if (!CFG.pay_online) parts.push(h("div", { class: "card" }, h("b", null, "Add money"), h("p", { class: "muted" }, "Online payment is not on yet. Send the amount to us by bank transfer and support will add it to your wallet within a few hours.")));
    if (ME.api_key) parts.push(h("div", { class: "card" }, h("b", null, "API key for your systems"), h("p", { class: "muted" }, "Post jobs from your own software with POST /api/v1/jobs and header X-Api-Key."), h("code", { class: "u-break" }, ME.api_key)));
  } else {
    const upi = h("input", { placeholder: "name@bank" }), amt = h("input", { type: "number", min: 100, value: Math.floor(w.withdrawable / 100) });
    parts.push(h("div", { class: "card box" }, h("h2", null, "Withdraw to UPI"), field("UPI ID", upi), field("Amount (Rs, minimum 100)", amt), w.withdrawable < w.balance ? h("p", { class: "muted" }, "You can withdraw " + rs(w.withdrawable) + " now. Earnings from the last " + w.hold_hours + " hours unlock a little later.") : null,
      h("p", { class: "muted" }, w.auto_payouts ? "Money is sent to your UPI automatically, usually within minutes." : "Withdrawals are sent by our team, usually within a day."), h("div", { class: "u-mt8" }, act("Withdraw", async () => { await post("/api/payouts", { upi: upi.value, amount: amt.value }); toast("Requested. Paid to your UPI soon."); walletPage(); }))));
    if (w.payouts.length) parts.push(h("h2", null, "Withdrawals"), h("div", { class: "card" }, h("table", null, ...w.payouts.map(p => h("tr", null, h("td", null, when(p.ts)), h("td", null, rs(p.amount)), h("td", null, p.upi), h("td", null, h("span", { class: "tag " + (p.status === "paid" ? "ok" : p.status === "rejected" ? "bad" : "") }, p.status)))))));
  }
  parts.push(h("h2", null, "History"), h("div", { class: "card" }, w.ledger.length ? h("table", null, ...w.ledger.map(l => h("tr", null, h("td", null, when(l.ts)), h("td", null, l.note), h("td", { class: l.amount < 0 ? "neg" : "pos" }, (l.amount < 0 ? "−" : "+") + rs(Math.abs(l.amount)))))) : h("p", { class: "muted" }, "Nothing yet.")));
  show(...parts);
}

async function profilePage() {
  const err = h("div", { class: "err" }), f = h("form", { class: "box card" });
  const name = h("input", { value: ME.name }), phone = h("input", { value: ME.phone || "", type: "tel" }), city = h("input", { value: ME.city || "" }), skills = h("input", { value: ME.skills || "" }), bio = h("textarea", null, ME.bio || "");
  const alerts = h("input", { type: "checkbox", checked: ME.alerts, id: "al" });
  f.append(field("Name", name), field("Mobile number (alerts go here)", phone), field("City", city), ME.role !== "company" ? field("Skills", skills) : null, field("About you", bio),
    h("label", { class: "chk", for: "al" }, alerts, " Send me alerts on WhatsApp/SMS"), err, h("button", { class: "btn", type: "submit" }, "Save"));
  f.addEventListener("submit", async e => { e.preventDefault(); try { ME = await api("PUT", "/api/me", { name: name.value, phone: phone.value, city: city.value, skills: skills.value, bio: bio.value, alerts: alerts.checked }); nav(); toast("Saved"); } catch (x) { err.textContent = x.message; } });
  show(h("h1", null, "My profile"), h("p", { class: "muted" }, ME.email + " · " + ME.role + (ME.rating.avg ? " · ★" + ME.rating.avg + " (" + ME.rating.count + ")" : "") + " · " + ME.jobs_done + " jobs done"), f,
    ME.role !== "company" ? h("div", { class: "card box u-mt8" }, h("b", null, "Job alerts near you"), h("p", { class: "muted" }, ME.has_location ? "Your area is saved (about 1 km accuracy). " : "We use your city. For better alerts, save your area."),
      act(ME.has_location ? "Update my area" : "📍 Save my area", async () => { const g = await getPos(); ME = await api("PUT", "/api/me", { name: ME.name, phone: ME.phone || "", city: ME.city || "", skills: ME.skills || "", bio: ME.bio || "", alerts: ME.alerts, lat: g.lat, lng: g.lng }); toast("Saved"); profilePage(); }, "alt"),
      ME.has_location ? [" ", act("Remove", async () => { ME = await api("PUT", "/api/me", { name: ME.name, phone: ME.phone || "", city: ME.city || "", skills: ME.skills || "", bio: ME.bio || "", alerts: ME.alerts, clear_location: true }); profilePage(); }, "alt")] : null,
      ME.verified ? h("p", { class: "tag ok" }, "ID verified ✓") : h("p", null, h("a", { href: "#/verify" }, "Verify my ID to take bigger jobs"))) : null,
    pushCard(),
    h("p", null, act("Log out", async () => { await post("/api/logout"); ME = null; nav(); go("#/"); }, "alt")));
}

async function adminPage() {
  const [d, k] = await Promise.all([get("/api/admin/summary"), get("/api/admin/kyc")]);
  const kv = o => Object.entries(o).map(([k, v]) => h("div", { class: "card" }, h("div", { class: "muted" }, k), h("div", { class: "big" }, v)));
  const cr = [h("input", { type: "email", placeholder: "user email" }), h("input", { type: "number", placeholder: "Rs" })];
  show(h("h1", null, "Admin"), h("div", { class: "grid" }, kv({ Workers: d.users.worker, Developers: d.users.developer, Companies: d.users.company, "Open jobs": d.jobs.open, "In progress": d.jobs.assigned, Paid: d.jobs.approved }),
    h("div", { class: "card" }, h("div", { class: "muted" }, "Fees earned"), h("div", { class: "big" }, rs(d.fees_earned))), h("div", { class: "card" }, h("div", { class: "muted" }, "Money held for jobs"), h("div", { class: "big" }, rs(d.held)))),
    h("h2", null, "ID checks (" + k.pending.length + ")"), h("div", { class: "list" }, k.pending.map(p => h("div", { class: "card" }, h("b", null, p.name + " · " + p.city + " · " + p.id_type + " …" + p.last4),
      h("div", { class: "two u-mt8" }, h("img", { class: "proof", src: "/api/kyc/" + p.user_id + "/id", alt: "ID" }), h("img", { class: "proof", src: "/api/kyc/" + p.user_id + "/selfie", alt: "Selfie" })),
      h("div", { class: "u-mt8" }, act("Approve", async () => { await post("/api/admin/kyc/" + p.user_id + "/approve"); adminPage(); }), " ", act("Reject", async () => { const r = prompt("What should they fix?"); if (!r) return; await post("/api/admin/kyc/" + p.user_id + "/reject", { reason: r }); adminPage(); }, "alt"))))),
    k.unsent ? h("p", { class: "muted" }, k.unsent + " WhatsApp/SMS messages are waiting. Connect your sender (WORKHUB_MSG_WEBHOOK).") : null,
    h("h2", null, "Withdrawal requests (" + d.payouts.length + ")"), h("div", { class: "list" }, d.payouts.map(p => h("div", { class: "card row" }, h("span", null, p.name + " · " + rs(p.amount) + " → " + p.upi),
      h("span", null, act("Mark paid", async () => { await post("/api/admin/payouts/" + p.id + "/paid"); adminPage(); }), " ", act("Reject", async () => { await post("/api/admin/payouts/" + p.id + "/reject"); adminPage(); }, "alt"))))),
    h("h2", null, "Disputes (" + d.disputes.length + ")"), h("div", { class: "list" }, d.disputes.map(j => h("div", { class: "card" }, h("a", { href: "#/job/" + j.id }, j.title), h("p", null, j.reject_reason),
      act("Pay worker", async () => { await post("/api/admin/jobs/" + j.id + "/resolve", { pay_worker: true }); adminPage(); }), " ", act("Refund company", async () => { await post("/api/admin/jobs/" + j.id + "/resolve", { pay_worker: false }); adminPage(); }, "alt")))),
    h("h2", null, "Add money to a company wallet"), h("div", { class: "card box" }, ...cr.map(i => h("div", { class: "u-mb8" }, i)), act("Add", async () => { await post("/api/admin/credit", { email: cr[0].value, amount: cr[1].value }); toast("Added"); })));
}

function loadCheckout() {
  return new Promise((res, rej) => { if (window.Razorpay) return res(); const s = document.createElement("script"); s.src = "https://checkout.razorpay.com/v1/checkout.js"; s.onload = res; s.onerror = () => rej(new Error("Could not load the payment window. Check your internet.")); document.head.append(s); });
}
// ---- router ----
const NEEDS_LOGIN = ["my", "post", "wallet", "profile", "admin", "alerts", "verify"];
async function route() {
  nav();
  const [path, qs] = (location.hash.slice(1) || "/").split("?"), seg = path.split("/").filter(Boolean);
  try {
    const p = seg[0] || "";
    if (NEEDS_LOGIN.includes(p) && !ME) return go("#/login");
    if (p === "") await home(); else if (p === "jobs") await jobs(qs); else if (p === "job") await jobPage(seg[1]);
    else if (p === "login" || p === "signup") authPage(p, qs); else if (p === "my") await myWork(); else if (p === "post") await postPage();
    else if (p === "wallet") await walletPage(); else if (p === "profile") await profilePage(); else if (p === "admin") await adminPage(); else if (p === "alerts") await alertsPage(); else if (p === "u") await userPage(seg[1]); else if (p === "verify") await verifyPage();
    else show(h("p", null, "Page not found. ", h("a", { href: "#/" }, "Go home")));
  } catch (e) { if (e.status === 401) { ME = null; nav(); return go("#/login"); } show(h("p", { class: "err" }, e.message), h("p", null, h("a", { href: "#/" }, "Go home"))); }
}
window.addEventListener("hashchange", route);
// ---- installable app, phone alerts, updates ----
const pushOK = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.addEventListener("message", e => { if (e.data && e.data.go) { location.hash = e.data.go; } });
}
async function pushSub() { const reg = await navigator.serviceWorker.ready; return reg.pushManager.getSubscription(); }
async function pushStatus() { if (!pushOK()) return "unsupported"; if (Notification.permission === "denied") return "blocked"; try { return (await pushSub()) ? "on" : "off"; } catch (e) { return "unsupported"; } }
async function pushOn() {
  if (await Notification.requestPermission() !== "granted") throw new Error("Notifications are blocked. Allow them in your browser settings.");
  const reg = await navigator.serviceWorker.ready, { key } = await get("/api/push/key");
  const raw = atob(key.replace(/-/g, "+").replace(/_/g, "/")), bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
  const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes });
  await post("/api/push/subscribe", { endpoint: sub.endpoint });
}
async function pushOff() { try { const sub = await pushSub(); if (sub) { await post("/api/push/unsubscribe", { endpoint: sub.endpoint }); await sub.unsubscribe(); } } catch (e) {} }
function pushCard() {
  const box = h("div", { class: "card box u-mt8" });
  const draw = async () => {
    const st = await pushStatus(); if (st === "unsupported") { box.replaceChildren(h("p", { class: "muted" }, "Phone alerts need an installed app or a newer browser. On iPhone, add WorkHub to the Home Screen first.")); return; }
    box.replaceChildren(h("b", null, "🔔 Phone alerts"), h("p", { class: "muted" }, st === "on" ? "On. New jobs and payments will ping this device." : st === "blocked" ? "Blocked in your browser settings." : "Get a ping the moment a job or payment arrives."),
      st === "blocked" ? null : act(st === "on" ? "Turn off" : "Turn on", async () => { if (st === "on") await pushOff(); else await pushOn(); draw(); }, st === "on" ? "alt" : ""));
  };
  draw(); return box;
}
let BUILD = null, SHOWN = false;
async function checkUpdate() {
  try { const d = await get("/api/meta"); if (BUILD && d.build !== BUILD && !SHOWN) { SHOWN = true;
      const bar = h("div", { class: "updbar" }, "A new version is ready. ", act("Update", async () => { try { const r = await navigator.serviceWorker.getRegistration(); if (r) await r.update(); const ks = await caches.keys(); await Promise.all(ks.map(k => caches.delete(k))); } catch (e) {} location.reload(); }));
      document.body.prepend(bar); } BUILD = BUILD || d.build; } catch (e) {}
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) checkUpdate(); }); window.addEventListener("online", checkUpdate); setInterval(checkUpdate, 600000); checkUpdate();
setInterval(async () => { if (!ME || document.hidden) return; try { const d = await get("/api/unread"); const n = d.unread + d.messages; if (n !== ME.unread) { ME.unread = n; nav(); } } catch (e) {} }, 30000);
(async () => { try { const d = await get("/api/me"); ME = d.user; CFG = d; } catch (e) {} route(); })();
})();
