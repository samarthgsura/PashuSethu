"use strict";
// The admin website. Farmers and paravets use the phone app; this site is only for admins.
const $ = id => document.getElementById(id);

// ---------- English or Kannada. The Kannada texts are in kn.js, with the English text as the key ----------
const remembered = () => { try { return localStorage.getItem("language"); } catch { return null; } };
const LANGUAGE = remembered() === "kn" ? "kn" : "en", LOCALE = `${LANGUAGE}-IN`;
function t(text, values = {}) {  // t("{n} animals", { n: 3 }). A text without a translation stays in English.
  const found = LANGUAGE === "kn" && Object.hasOwn(KANNADA, text) ? KANNADA[text] : text;
  return String(found).replace(/\{(\w+)\}/g, (all, key) => values[key] ?? all);
}
document.documentElement.lang = LANGUAGE;
if (LANGUAGE === "kn") {
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), texts = [];
  while (walk.nextNode()) if (walk.currentNode.data.trim()) texts.push(walk.currentNode);
  for (const node of texts) node.data = node.data.replace(node.data.trim(), () => t(node.data.trim()));
  for (const name of ["aria-label", "alt"]) for (const el of document.querySelectorAll(`[${name}]`)) el.setAttribute(name, t(el.getAttribute(name)));
}
$("language").textContent = LANGUAGE === "kn" ? "English" : "ಕನ್ನಡ"; $("language").lang = LANGUAGE === "kn" ? "en" : "kn";
$("language").addEventListener("click", () => {  // kept on this computer only: an admin has no saved language
  try { localStorage.setItem("language", LANGUAGE === "kn" ? "en" : "kn"); } catch { return; }
  location.reload();
});

// ---------- Talking to the server ----------
const ask = (path, options) => fetch(path, options).catch(() => { throw new Error("No connection. Check the internet and try again."); });

async function api(path, body, method = "POST") {
  const res = await ask(path, body === undefined ? {} : {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    const text = Array.isArray(d) ? d.map(e => e.msg.replace("Value error, ", "")).join(" ") : d?.message || d;
    throw Object.assign(new Error(text || "Something went wrong."), { status: res.status, changed: !!d?.server_version });
  }
  return data;
}

// ---------- Small helpers ----------
const make = (tag, props = {}, ...inside) => { const el = Object.assign(document.createElement(tag), props); el.append(...inside); return el; };
const item = (title, ...rest) => make("li", {}, make("b", { textContent: title }), ...rest);
const note = text => make("small", {}, make("br"), text);
const options = (select, rows, first) => select.replaceChildren(
  ...(first ? [Object.assign(new Option(t(first), ""), { disabled: true, selected: true })] : []), ...rows.map(([text, value]) => new Option(text, value)));
const villages = async () => (await api("/villages")).villages.map(v => [v.name, v.village_id]);
const animalName = a => `${t(a.species ? a.species[0].toUpperCase() + a.species.slice(1) : "Animal")} ${a.animal_id}`;
const tagText = a => a.ear_tag ? t("Ear tag {ear_tag}", a) : t("No ear tag");
const symptomText = s => !s ? t("No symptoms written") : LANGUAGE === "en" ? s : s.split(", ").map(x => {  // saved in English, shown in your language
  const known = x[0].toUpperCase() + x.slice(1);
  return t(known) === known ? x : t(known);
}).join(", ");
const today = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });  // the server counts days in Indian time too
// "2026-12-18" or a full time -> "18 Dec" or "18 Dec 2026". Put together here, because browsers order Kannada dates oddly.
const shortDay = iso => {
  const d = new Date(iso.length === 10 ? `${iso}T00:00` : iso);
  return `${d.getDate()} ${d.toLocaleDateString(LOCALE, { month: "short" })}`;
};
const day = iso => `${shortDay(iso)} ${new Date(iso.length === 10 ? `${iso}T00:00` : iso).getFullYear()}`;
const plural = (n, one, many = `${one}s`) => t(`{n} ${n === 1 ? one : many}`, { n: n.toLocaleString("en-IN") });
const phone = (who, number) => make("small", {}, `${who}: `, make("a", { href: `tel:${number}`, textContent: number }));
let ids = 0;

function say(text = "", bad = false) { $("message").textContent = t(text); $("message").className = bad ? "bad" : ""; }

function tell(text, bad = false) {
  $("saved").className = bad ? "bad" : ""; $("saved").hidden = false; $("saved-text").textContent = t(text);
}

function failed(e) {
  if (e.status === 401) { showForm(); say("Please log in again.", true); return; }
  tell(e instanceof TypeError ? "No connection to the server. Nothing was saved." : e.message, true);
}

function button(text, work, className = "") {
  const b = make("button", { type: "button", textContent: t(text), className });
  b.addEventListener("click", async () => {
    const focused = document.activeElement === b;
    b.disabled = true;  // a double click saves once
    try { await work(b); } catch (e) { failed(e); }
    b.disabled = false;
    if (focused && b.isConnected && document.activeElement === document.body) b.focus();
  });
  return b;
}

function field(label, control) {
  control.id = `field-${++ids}`;
  return make("div", { className: "field" }, make("label", { htmlFor: control.id, textContent: t(label) }), control);
}

// A row of buttons under a card. Each one opens its own small panel below.
function actions(card, list) {
  const space = make("div", { className: "panel", hidden: true }), row = make("div", { className: "acts" });
  for (const [text, build] of list) {
    const b = button(text, async () => {
      const open = b.getAttribute("aria-expanded") === "true";
      for (const other of row.children) other.setAttribute("aria-expanded", "false");
      space.hidden = true;
      if (open) return;
      $("saved").hidden = true;  // an old message must not cover the new panel
      space.replaceChildren(...await build());
      space.hidden = false; b.setAttribute("aria-expanded", "true");
    }, "small");
    b.setAttribute("aria-expanded", "false"); b.setAttribute("aria-label", `${t(text)}: ${card.firstChild.textContent}`);
    row.append(b);
  }
  card.append(row, space);
  return card;
}

// ---------- Login: email and password, then a 6-digit code from an authenticator app ----------
let mfa = "";  // "", "setup" or "code"

function draw() {
  const show = { password: !mfa, setup: mfa === "setup", mfa: !!mfa };
  for (const el of document.querySelectorAll("[data-show]")) el.hidden = !show[el.dataset.show];
  $("go").textContent = t(mfa ? "Check code" : "Next");
  $("restart").hidden = !mfa;
}

async function submit() {
  if (mfa) {
    await api("/auth/admin/mfa", { code: $("code").value });
    showForm();
    return showHome();
  }
  const step = await api("/auth/admin/login", { email: $("email").value, password: $("password").value });
  mfa = step.next; $("password").value = "";
  if (mfa === "setup") { $("qr").src = step.qr; $("secret").textContent = step.secret; }
  draw(); $("code").focus();
}

function showForm() {
  forgetPerson();
  $("home").hidden = true; $("form").hidden = false; $("badge").hidden = true;
  mfa = "";
  for (const id of ["password", "code"]) $(id).value = "";
  $("qr").removeAttribute("src"); $("secret").textContent = "";
  for (const id of ["admin-message", "remind-message", "reach", "dashboard-message"]) $(id).textContent = "";
  draw();
}

async function showHome() {
  const me = await api("/auth/me");
  if (me.role !== "admin") {  // a farmer's or paravet's login from the app is not for this site
    await api("/auth/logout", {}).catch(() => {});
    throw Object.assign(new Error("This website is only for admins. Farmers and paravets: please use the PashuSetu app."), { status: 403 });
  }
  $("form").hidden = true; $("home").hidden = false; $("badge").hidden = false;
  $("hello").textContent = t("Hello, {name}", { name: me.name });
  $("intro").textContent = t("You are logged in as an admin.");
  $("find").value = ""; $("nocare").checked = false; $("saved").hidden = true;
  $("tabs").replaceChildren(...TABS.map(([tab, text]) => {
    const b = make("button", { type: "button", textContent: t(text) });
    b.dataset.open = tab; b.addEventListener("click", () => openTab(tab));
    return b;
  }));
  openTab(TABS[0][0]);
  await refresh();
}

// ---------- Tabs ----------
const TABS = [["dashboard", "Dashboard"], ["people", "People"], ["animals", "Animals"], ["sick", "Sick"], ["outbreaks", "Alerts"], ["records", "Records"]];

function openTab(tab) {
  for (const b of $("tabs").children) b.setAttribute("aria-pressed", String(b.dataset.open === tab));
  for (const el of document.querySelectorAll("[data-tab]")) el.hidden = el.dataset.tab !== tab;
}

// ---------- Dashboard ----------
const tip = Object.assign(document.createElement("div"), { id: "tip", hidden: true });
document.body.append(tip);
function explain(el, value, label) {  // the same words on hover, on keyboard focus and for screen readers
  el.setAttribute("tabindex", "0"); el.setAttribute("role", "img"); el.setAttribute("aria-label", `${label}: ${value}`);
  const show = () => {
    tip.replaceChildren(Object.assign(document.createElement("b"), { textContent: value }), label);
    tip.hidden = false;
    const box = el.getBoundingClientRect(), size = tip.getBoundingClientRect();
    tip.style.left = `${Math.max(8, Math.min(innerWidth - size.width - 8, box.left + box.width / 2 - size.width / 2))}px`;
    tip.style.top = `${box.top - size.height - 6 < 8 ? box.bottom + 6 : box.top - size.height - 6}px`;
  };
  const hide = () => { tip.hidden = true; };
  for (const e of ["pointerenter", "focus"]) el.addEventListener(e, show);
  for (const e of ["pointerleave", "blur"]) el.addEventListener(e, hide);
}

const svg = (name, attributes, text) => {
  const el = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
};

const WEEKS = { start: w => w.monday, last: "this week", tip: "Week from {date}", none: "None in these weeks" };
const DAYS = { start: d => d.day, last: "today", tip: "{date}", none: "Nothing is entered yet" };
function columns(box, weeks, key, one, names = WEEKS) {  // an empty value means "not entered", which is not zero
  const W = 388, H = 120, base = 96, slot = W / weeks.length, wide = Math.min(24, slot - 8);
  const most = Math.max(...weeks.map(w => w[key])), plot = svg("svg", { viewBox: `0 0 ${W} ${H}` });
  const highest = weeks.findLastIndex(w => w[key] === most), every = weeks.length > 8 ? 4 : 2;
  weeks.forEach((w, i) => {
    const x = i * slot + (slot - wide) / 2, h = most ? w[key] / most * (base - 20) : 0, r = Math.min(4, h), y = base - h;
    const g = svg("g", {});
    g.append(svg("rect", { class: "slot", x: i * slot + 1, y: 2, width: slot - 2, height: H - 4, rx: 4 }));
    if (h) g.append(svg("path", { class: "bar", d: `M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + wide - r}Q${x + wide},${y} ${x + wide},${y + r}V${base}Z` }));
    if (most && i === highest) g.append(svg("text", { class: "top", x: x + wide / 2, y: y - 5, "text-anchor": "middle" }, w[key].toLocaleString("en-IN")));
    if ((weeks.length - 1 - i) % every === 0)
      g.append(svg("text", { x: i * slot + slot / 2, y: H - 6, "text-anchor": "middle" }, i === weeks.length - 1 ? t(names.last) : shortDay(names.start(w))));
    explain(g, w[key] === null ? t("Not entered") : plural(w[key], one), t(names.tip, { date: shortDay(names.start(w)) }));
    plot.append(g);
  });
  plot.append(svg("line", { class: "line", x1: 0, x2: W, y1: base, y2: base }));
  if (!most) plot.append(svg("text", { x: W / 2, y: base / 2, "text-anchor": "middle" }, t(names.none)));
  box.replaceChildren(plot);
}

const fill = (table, rows) => document.querySelector(`${table} tbody`).replaceChildren(...rows.map(cells =>
  make("tr", {}, ...cells.map(c => make("td", { textContent: c })))));

async function showDashboard() {
  const d = await api("/admin/dashboard"), a = d.attention, n = v => v.toLocaleString("en-IN");
  $("totals").replaceChildren(...[["Farmers", d.totals.farmers], ["Active paravets", d.totals.paravets], ["Animals", d.totals.animals],
    ["Villages", d.totals.villages]].map(([name, value]) => make("div", {}, make("dt", { textContent: t(name) }), make("dd", { textContent: n(value) }))));
  const todo = [
    [a.outbreaks_open, "open outbreak alert", "open outbreak alerts", true],
    [a.sick_open, "sick report waiting for treatment", "sick reports waiting for treatment", a.sick_urgent > 0, a.sick_urgent && t("{n} urgent", { n: n(a.sick_urgent) })],
    [a.milk_drops, "animal giving much less milk than usual", "animals giving much less milk than usual", true],
    [a.doses_overdue, "overdue vaccine dose", "overdue vaccine doses", true],
    [a.doses_due_7_days, "dose due in the next 7 days", "doses due in the next 7 days"],
    [a.paravets_waiting, "paravet waiting for approval", "paravets waiting for approval"],
    [a.animals_unchecked, "animal waiting for a paravet's check", "animals waiting for a paravet's check"],
    [a.animals_without_paravet, "animal without a paravet", "animals without a paravet"],
    [a.farmers_without_village, "farmer without a village (gets no outbreak alerts)", "farmers without a village (get no outbreak alerts)"],
  ].filter(([count]) => count);
  $("attention").replaceChildren(...todo.map(([count, one, many, urgent, more]) =>
    make("li", {}, make("b", { textContent: n(count), className: urgent ? "urgent" : "" }), t(count === 1 ? one : many) + (more ? ` (${more})` : ""))));
  if (!todo.length) $("attention").append(item(t("Nothing needs attention.")));
  $("coverage").replaceChildren(...d.coverage.map(c => {
    const bar = make("span"), row = make("div", { className: "meter" }, c.vaccine, make("i", {}, bar), make("output", { textContent: c.percent === null ? "–" : `${c.percent}%` }));
    bar.style.width = `${c.percent ?? 0}%`;
    explain(row, t("Protected: {n} of {all}", { n: n(c.protected), all: n(c.animals) }), c.vaccine);
    return row;
  }));
  columns($("doses"), d.weeks, "doses", "dose");
  columns($("sick"), d.weeks, "sick_reports", "sick report");
  $("trouble").hidden = !d.villages.length;
  fill("#trouble", d.villages.map(v => [v.village ?? t("Village not set"), n(v.doses_overdue), n(v.sick_open)]));
  fill("#coverage-table", d.coverage.map(c => [c.vaccine, n(c.protected), n(c.animals)]));
  fill("#week-table", d.weeks.map(w => [shortDay(w.monday), n(w.doses), n(w.sick_reports)]));
}

// ---------- People: approve, reject and block paravets ----------
let carers = [];

async function showPeople() {
  const [waiting, active, blocked] = await Promise.all(["pending", "active", "blocked"].map(s => api(`/admin/paravets?status=${s}&limit=200`)));
  carers = active.paravets;
  const about = p => note(`${p.phone} · ${t(p.cadre)} · ${p.village || t("village not given")}`);
  const decide = (p, decision, text, reason) => api(`/admin/paravets/${p.paravet_id}/decision`, { decision, ...(reason && { reason }) })
    .then(refresh).then(() => tell(`${p.name}: ${t(text)}.`));
  $("pending").replaceChildren(...waiting.paravets.map(p => {
    const reason = make("input", { placeholder: t("Reason (needed to reject)"), maxLength: 200 });
    reason.setAttribute("aria-label", `${t("Reason")}: ${p.name}`);
    return item(p.name, about(p), reason, make("div", { className: "row" },
      button("Approve", () => decide(p, "approve", "approved", reason.value.trim())),
      button("Reject", () => decide(p, "reject", "rejected", reason.value.trim()), "no")));
  }));
  if (!waiting.count) $("pending").append(item(t("Nobody is waiting.")));
  $("active").replaceChildren(...active.paravets.map(p => actions(item(p.name, about(p)), [["Block", () => {
    const reason = make("input", { maxLength: 200 });
    return [field("Reason", reason), button("Block and log out", () => {
      if (reason.value.trim().length < 2) throw new Error("Give a reason.");
      return decide(p, "block", "blocked", reason.value);
    }, "no")];
  }]])));
  if (!active.count) $("active").append(item(t("No active paravets.")));
  $("blocked").replaceChildren(...blocked.paravets.map(p => make("li", {}, make("b", { textContent: p.name }), about(p), button("Approve again", () => decide(p, "approve", "approved"), "small"))));
  if (!blocked.count) $("blocked").append(item(t("Nobody is blocked.")));
}

// ---------- Animals ----------
let lastAnimal = 0, search = 0;

async function historyOf(a) {
  const h = await api(`/animals/${a.animal_id}/history`);
  const rows = [...h.vaccinations.map(v => [v.given_on, t("{vaccine} vaccine", v), `${v.paravet} · ${t("Next dose: {date}", { date: v.next_due ? day(v.next_due) : "–" })}`]),
    ...h.treatments.map(m => [m.treated_on, m.medicine, [m.for && symptomText(m.for), m.paravet].filter(Boolean).join(" · ")])].sort((x, y) => y[0].localeCompare(x[0]));
  return [make("ul", {}, ...(rows.length ? rows.map(([when, what, more]) => item(what, note(`${day(when)} · ${more}`))) : [item(t("Nothing is recorded yet."))]))];
}

async function careForm(a) {
  const { paravets } = await api(`/animals/${a.animal_id}`), taken = paravets.map(p => p.paravet_id), pick = make("select");
  options(pick, carers.filter(p => !taken.includes(p.paravet_id)).map(p => [`${p.name}${p.village ? `, ${p.village}` : ""}`, p.paravet_id]), "Choose a paravet");
  return [make("ul", {}, ...(paravets.length ? paravets.map(p => make("li", {}, p.name, button("Remove", async () => {
    await api(`/admin/paravets/${p.paravet_id}/animals/${a.animal_id}`, {}, "DELETE");
    await refresh(); tell(`${animalName(a)}: ${t("{name} no longer looks after it.", p)}`);
  }, "small"))) : [item(t("Nobody looks after this animal."))])),
  field("Add a paravet", pick), button("Save", async () => {
    if (!pick.value) throw new Error("Choose a paravet.");
    await api(`/admin/paravets/${pick.value}/animals`, { animal_id: a.animal_id });
    const who = pick.selectedOptions[0].textContent;
    await refresh(); tell(`${animalName(a)}: ${t("{name} now looks after it.", { name: who })}`);
  })];
}

async function milkChart(a) {
  const { entries, average } = await api(`/milk?animal_id=${a.animal_id}&days=14`), litres = new Map(entries.map(e => [e.day, e.litres]));
  const days = Array.from({ length: 14 }, (_, i) => { const d = new Date(`${today()}T00:00`); d.setDate(d.getDate() - 13 + i); const iso = d.toLocaleDateString("en-CA"); return { day: iso, litres: litres.get(iso) ?? null }; });
  const box = make("div", { className: "chart" });
  columns(box, days, "litres", "litre", DAYS);
  return [make("p", { textContent: `${t("Milk in the last 14 days.")}${entries.length ? ` ${t("Average for a day: {milk}", { milk: plural(average, "litre") })}` : ""}` }), box,
    make("details", {}, make("summary", { textContent: t("Show as a list") }), make("ul", {}, ...entries.map(e => item(plural(e.litres, "litre"),
      note([day(e.day), e.eating === false && t("Not eating"), e.fever && t("Fever")].filter(Boolean).join(" · "))))))];
}

const checkText = a => a.checked ? t("Checked by {name} on {date}", { name: a.checked_by ?? "", date: day(a.checked_at) }) : t("Not checked yet");

function animalCard(a) {
  const card = item(animalName(a), note([tagText(a), a.owner, a.status !== "active" && t(a.status === "sold" ? "Sold" : "Dead"), checkText(a)].filter(Boolean).join(" · ")));
  return actions(card, [["Paravets", () => careForm(a)], ["Milk", () => milkChart(a)], ["History", () => historyOf(a)]]);
}

async function showUnchecked() {
  const { animals } = await api("/animals?checked=false&status=active&limit=100");
  $("unchecked").replaceChildren(...animals.map(a => actions(item(animalName(a), note([a.name, a.owner, tagText(a)].filter(Boolean).join(" · "))),
    [["Paravets", () => careForm(a)]])));
  if (!animals.length) $("unchecked").append(item(t("Every animal has been checked.")));
  if (animals.length === 100) $("unchecked").append(item(t("Only the first 100 are shown.")));
}

async function showAnimals(more = false) {
  const mine = ++search, find = $("find").value.trim();
  if (find && !/^[0-9]{1,12}$/.test(find)) { $("animal-list").replaceChildren(item(t("An ear tag has only digits."))); $("more").hidden = true; return; }
  const query = new URLSearchParams({ limit: 20, after_id: more ? lastAnimal : 0, ...(find && { ear_tag: find }), ...($("nocare").checked && { without_paravet: true }) });
  const { animals } = await api(`/animals?${query}`);
  if (mine !== search) return;  // a newer search was started meanwhile
  if (!more) $("animal-list").replaceChildren();
  $("animal-list").append(...animals.map(animalCard));
  if (!$("animal-list").children.length) $("animal-list").append(item(t(find || $("nocare").checked ? "No animal found." : "No animals yet.")));
  lastAnimal = animals.at(-1)?.animal_id ?? lastAnimal;
  $("more").hidden = animals.length < 20;
}

// ---------- Sick animals ----------
const sounds = new Set();  // voice notes and photos kept in memory, forgotten at logout

async function playVoice(r) {
  const res = await ask(`/sick-reports/${r.report_id}/voice`);
  if (!res.ok) throw Object.assign(new Error("The voice note could not be loaded."), { status: res.status });
  const url = URL.createObjectURL(await res.blob()); sounds.add(url);
  return [make("audio", { controls: true, src: url })];
}

async function showPhoto(r) {
  const res = await ask(`/sick-reports/${r.report_id}/photo`);
  if (!res.ok) throw Object.assign(new Error("The photo could not be loaded."), { status: res.status });
  const url = URL.createObjectURL(await res.blob()); sounds.add(url);
  return [make("img", { src: url, alt: t("Photo of {name}", { name: animalName(r) }), className: "photo" })];
}

const FINDINGS = {
  possible_lsd: "Photo AI: possible lumpy skin disease ({percent}% sure)",
  possible_fmd: "Photo AI: possible foot-and-mouth disease ({percent}% sure)",
  looks_healthy: "Photo AI: no sign of disease seen ({percent}% sure)",
  unclear: "Photo AI: not sure. Check the animal.",
};
function aiLine(ai) {  // a hint for the paravet, never a diagnosis
  const line = make("p", { className: ai.finding.startsWith("possible") ? "ai warn" : "ai" },
    t(FINDINGS[ai.finding] ?? "Photo AI: not sure. Check the animal.", { percent: Math.round(ai.confidence * 100) }), make("br"),
    make("small", { textContent: t("A hint, not a diagnosis.") }));
  return line;
}

function reportCard(r) {
  const card = item(animalName(r), make("span", { className: r.urgency === "urgent" ? "tag urgent" : "tag", textContent: t(r.urgency === "urgent" ? "Urgent" : "Waiting") }),
    note(`${symptomText(r.symptoms)} · ${day(r.reported_at)}`), make("br"), phone(r.owner, r.owner_phone));
  if (r.ai) card.append(aiLine(r.ai));
  const list = [];
  if (r.has_photo) list.push(["Photo", () => showPhoto(r)]);
  if (r.has_voice) list.push(["Listen", () => playVoice(r)]);
  return list.length ? actions(card, list) : card;
}

async function showReports() {
  const { reports } = await api("/sick-reports?limit=100&status=open");
  $("report-list").replaceChildren(...reports.map(reportCard));
  if (!reports.length) $("report-list").append(item(t("No sick animal is waiting.")));
  if (reports.length === 100) $("report-list").append(item(t("Only the first 100 are shown.")));
}

async function showDrops() {
  const { drops } = await api("/milk/drops");
  for (const box of document.querySelectorAll(".drops")) {
    box.hidden = !drops.length;
    box.querySelector("ul").replaceChildren(...drops.map(d => {
      const card = item(`${animalName(d)}: ${t("{percent}% less milk", d)}`, note(`${day(d.day)}: ${plural(d.litres, "litre")}. ${t("Usual: {milk}", { milk: plural(d.usual, "litre") })}`),
        make("br"), phone(d.owner, d.owner_phone));
      card.className = "alert";
      return card;
    }));
  }
}

// ---------- Outbreak alerts, reminders and villages ----------
async function showOutbreaks() {
  const [open, all, menu] = await Promise.all([api("/outbreaks"), villages(), api("/vaccines")]);
  const chosen = [$("disease").value, $("centre").value];
  options($("disease"), menu.vaccines.map(v => [v.disease, v.disease]), "Choose a disease");
  options($("centre"), all, "Choose a village");
  if (chosen[0]) $("disease").value = chosen[0];
  if (chosen[1]) $("centre").value = chosen[1];
  $("outbreaks").replaceChildren(...open.alerts.map(a => {
    const reason = make("input", { placeholder: t("Reason for closing"), maxLength: 150 });
    reason.setAttribute("aria-label", `${t("Reason for closing")}: ${a.disease}, ${a.village}`);
    const told = make("small", { role: "status" });
    api(`/admin/outbreaks/${a.alert_id}/sms`).then(s => told.textContent = smsText(s)).catch(() => {});
    return item(`${a.disease}, ${a.village}`, note(t("Within {radius_km} km, since {date}", { ...a, date: day(a.since) })), make("br"), told,
      button("Send SMS", async () => { told.textContent = smsText(await api(`/admin/outbreaks/${a.alert_id}/sms`, {})); }, "small"),
      reason, button("Close this alert", async () => {
        await api(`/admin/outbreaks/${a.alert_id}/close`, { reason: reason.value });
        await refresh(); $("reach").textContent = t("Alert closed.");
      }));
  }));
  if (!open.count) $("outbreaks").append(item(t("No open alerts.")));
}

// Never names or numbers: only how many were told.
const smsText = s => [s.error && t(s.error), t("SMS sent: {n}", { n: s.sent }), s.failed ? t("failed: {n}", { n: s.failed }) : "",
  s.still_waiting ? t("still waiting: {n} (press Send SMS again later)", { n: s.still_waiting }) : t("everyone with SMS on has been told")]
  .filter(Boolean).join(" · ");

const inside = r => `${t("Inside this area:")} ${[plural(r.villages, "village"), plural(r.farmers, "farmer"),
  plural(Object.values(r.animals).reduce((a, b) => a + b, 0), "animal"), plural(r.paravets, "paravet")].join(", ")}.`;

for (const id of ["check", "raise"]) $(id).addEventListener("click", async () => {
  $(id).disabled = true;
  try {
    const centre = $("centre").value, km = Number($("radius").value);
    if (!centre) throw new Error("Choose a village.");
    if (id === "check") $("reach").textContent = inside(await api(`/admin/outbreaks/preview?village_id=${centre}&radius_km=${km}`));
    else {
      if (!$("disease").value) throw new Error("Choose a disease.");
      const r = await api("/admin/outbreaks", { disease: $("disease").value, village_id: Number(centre), radius_km: km });
      await refresh();
      $("reach").textContent = `${t("Alert raised.")} ${inside(r)} ${r.sms ? smsText(r.sms) : ""}`;
    }
  } catch (e) { if (e.status === 401) failed(e); else $("reach").textContent = t(e.message); }
  $(id).disabled = false;
});

async function showReminders() {
  const r = await api("/admin/reminders");
  $("remind-intro").textContent = r.waiting ? t("People waiting for an SMS: {n}", { n: r.waiting }) : t("Nobody is waiting for an SMS.");
  $("remind").replaceChildren(...r.people.map(p => item(`${p.name} (${t(p.role)})`, note(p.text))));
  $("remind-send").hidden = !r.waiting;
}

$("remind-send").addEventListener("click", async () => {
  $("remind-send").disabled = true;
  try {
    const r = await api("/admin/reminders/send", {});
    await refresh();
    $("remind-message").textContent = t("Sent: {sent}. Failed: {failed}. Still waiting: {still_waiting}.", r);
  } catch (e) { if (e.status === 401) failed(e); else $("remind-message").textContent = t(e.message); }
  $("remind-send").disabled = false;
});

$("add-village").append(button("Add this village", async () => {
  const v = { name: $("v-name").value.trim(), lat: parseFloat($("v-lat").value), lon: parseFloat($("v-lon").value) };
  if (v.name.length < 2 || Number.isNaN(v.lat) || Number.isNaN(v.lon)) throw new Error("Fill in the name, latitude and longitude.");
  await api("/admin/villages", v);
  for (const id of ["v-name", "v-lat", "v-lon"]) $(id).value = "";
  await refresh(); tell(t("Added: {name}", v));
}));

// ---------- Records: the database and the audit log ----------
async function showRecords() {
  const [d, log, seal] = await Promise.all([api("/admin/database"), api("/admin/audit-log?limit=10"), api("/admin/audit-log/verify")]);
  $("database").replaceChildren(
    item(`PostgreSQL ${d.postgresql}, PostGIS ${d.postgis}`, note(`${d.size_mb} MB · ${t("Connections in use: {connections} of {max_connections}", d)}`)),
    item(t("Tables with Row Level Security: {tables_with_rls}", d), note(t("The app uses the limited account {account}", d))),
    ...(d.problems.length ? d.problems.map(p => item(t("Needs attention"), note(p))) : [item(t("No problems found."))]));
  $("seal").textContent = seal.ok ? t("Entries checked: {rows_checked}. Nothing was changed.", seal)
                                  : t("Warning: the log was changed at entry {first_bad_row}.", seal);
  $("log").replaceChildren(...log.entries.map(e => item(`${e.admin}: ${e.action.replace("_", " ")}`,
    note([e.table && `${e.table} ${e.record_id ?? ""}`, e.details, new Date(e.at).toLocaleString(LOCALE)].filter(Boolean).join(" · ")))));
}

// ---------- Everything at once ----------
async function refresh() {
  try { await showDashboard(); $("dashboard-message").textContent = ""; }
  catch (e) { if (e.status === 401) throw e; $("dashboard-message").textContent = `${t("The dashboard could not be loaded.")} ${t(e.message)}`; }  // the rest still works
  await Promise.all([showPeople(), showUnchecked(), showAnimals(), showReports(), showDrops(), showOutbreaks(), showReminders(), showRecords()]);
}

function forgetPerson() {  // the next person at this computer must not find anything
  tip.hidden = true; carers = []; search++; closeScanner();
  for (const url of sounds) URL.revokeObjectURL(url);
  sounds.clear();
  for (const list of document.querySelectorAll("#home ul, #home tbody, #totals, #coverage, #tabs, .chart")) list.replaceChildren();
  $("saved").hidden = true; $("hello").textContent = $("intro").textContent = "";
}

$("form").addEventListener("submit", async event => {
  event.preventDefault();
  $("go").disabled = true; say();
  try { await submit(); } catch (e) { say(e.message, true); }
  $("go").disabled = false;
});
$("restart").addEventListener("click", () => { say(); showForm(); });
$("logout").addEventListener("click", async () => {
  try { await api("/auth/logout", {}); showForm(); say("You have logged out."); }
  catch (e) { failed(e); }
});
$("close").addEventListener("click", () => { $("saved").hidden = true; });
$("more").addEventListener("click", () => showAnimals(true).catch(failed));
let typing;
$("find").addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(() => showAnimals().catch(failed), 300); });
$("find-scan").addEventListener("click", () => openScanner(number => { $("find").value = number; $("nocare").checked = false; showAnimals().catch(failed); }).catch(failed));
$("nocare").addEventListener("change", () => showAnimals().catch(failed));

// Starts once every script of the page has loaded (the scanner's too)
document.addEventListener("DOMContentLoaded", () => {
  draw();
  showHome().catch(e => { showForm(); if (e.status !== 401) say(e.message, true); });
});
