// Dashboard UI. All matching happens in worker.js (Python via Pyodide).

const $ = (sel, root = document) => root.querySelector(sel);
const PAGE = 50;

const STATUS = {
  MATCHED: { label: "Matched", cls: "good" },
  MATCHED_WITH_DIFFERENCES: { label: "Matched, with differences", cls: "warn" },
  REVIEW: { label: "Needs review", cls: "serious" },
  MISSING_IN_2B: { label: "Not in GSTR-2B", cls: "crit" },
  MISSING_IN_BOOKS: { label: "Not in your books", cls: "neutral" },
  DUPLICATE_IN_BOOKS: { label: "Duplicate entry", cls: "dup" },
};
const DIFF = {
  AMOUNT: "Amount", TAX_HEAD: "Tax type", DATE: "Date", GSTIN: "GSTIN", LATE: "Filed late",
  FORMAT: "Invoice no. format", ROUNDING: "Rounding", UNKNOWN_SUPPLIER: "Unknown supplier",
};
const INFO_DIFFS = new Set(["FORMAT", "ROUNDING"]);
const IMS = {
  ACCEPT: { label: "Accept", cls: "good" },
  PENDING: { label: "Keep pending", cls: "serious" },
  REJECT: { label: "Reject", cls: "crit" },
};
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// ---------------------------------------------------------------- formatting
const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", minimumFractionDigits: 2 });
const inr0 = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const int = new Intl.NumberFormat("en-IN");
const money = (s) => (s === "" || s == null ? "" : inr.format(Number(s)));
const paise = (p, whole = false) => (whole ? inr0 : inr).format(p / 100);
// Round down so 99.95% never displays as a perfect 100%.
const pct = (x) => (x === 1 || x === 0 ? `${x * 100}%` : `${(Math.floor(x * 1000) / 10).toFixed(1)}%`);
const period = (p) => `${MONTHS[Number(p.slice(0, 2)) - 1]} ${p.slice(2)}`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (map, key) => key && map[key] ? `<span class="badge ${map[key].cls}">${esc(map[key].label)}</span>` : "";

// ---------------------------------------------------------------- worker
const worker = new Worker("worker.js");
let seq = 0;
const pending = new Map();
worker.onmessage = ({ data }) => {
  if (data.type === "progress") return setStatus(data.text, true);
  const p = pending.get(data.id);
  if (!p) return;
  pending.delete(data.id);
  if (!data.ok) return p.reject(new Error(data.error));
  const parsed = JSON.parse(data.json);
  parsed.error ? p.reject(new Error(parsed.error)) : p.resolve(parsed);
};
const call = (cmd, args) => new Promise((resolve, reject) => {
  const id = ++seq;
  pending.set(id, { resolve, reject });
  worker.postMessage({ id, cmd, args });
});
call("warm").then(() => { if (!busy) setStatus(""); }).catch(() => {});

// ---------------------------------------------------------------- status
let busy = false;
function setStatus(text, spinning = false, error = false) {
  const el = $("#status");
  el.classList.toggle("error", error);
  el.innerHTML = text ? `${spinning ? '<span class="spinner" aria-hidden="true"></span>' : ""}${esc(text)}` : "";
}
function setBusy(on) {
  busy = on;
  for (const id of ["run-files", "run-demo", "get-samples"]) $("#" + id).disabled = on;
}
async function run(label, cmd, args) {
  setBusy(true);
  setStatus(label, true);
  try {
    const data = await call(cmd, args);
    setStatus("");
    return data;
  } catch (err) {
    setStatus(err.message, false, true);
    return null;
  } finally {
    setBusy(false);
  }
}

// ---------------------------------------------------------------- inputs
const regInput = $("#register-input");
const twobInput = $("#twob-input");
let regFile = null;
let twobFiles = [];

function showFiles() {
  $("#register-name").textContent = regFile ? regFile.name : "No file chosen";
  $("#register-name").classList.toggle("has", !!regFile);
  $("#twob-name").textContent = twobFiles.length
    ? (twobFiles.length === 1 ? twobFiles[0].name : `${twobFiles.length} files: ${twobFiles.map((f) => f.name).join(", ")}`)
    : "No files chosen";
  $("#twob-name").classList.toggle("has", twobFiles.length > 0);
}
regInput.addEventListener("change", () => { regFile = regInput.files[0] || null; showFiles(); });
twobInput.addEventListener("change", () => { twobFiles = [...twobInput.files]; showFiles(); });

for (const [box, onDrop] of [
  [$(".copy.books"), (files) => { regFile = files.find((f) => /\.csv$/i.test(f.name)) || files[0]; }],
  [$(".copy.portal"), (files) => { twobFiles = files.filter((f) => /\.json$/i.test(f.name)); }],
]) {
  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("drag"); });
  box.addEventListener("dragleave", () => box.classList.remove("drag"));
  box.addEventListener("drop", (e) => {
    e.preventDefault();
    box.classList.remove("drag");
    onDrop([...e.dataTransfer.files]);
    showFiles();
  });
}

$("#upload").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!regFile) return setStatus("Choose your purchase register CSV first.", false, true);
  if (!twobFiles.length) return setStatus("Add at least one GSTR-2B JSON file.", false, true);
  const register = await regFile.text();
  const twob = await Promise.all(twobFiles.map((f) => f.text()));
  const names = twobFiles.map((f) => f.name);
  const data = await run("Reconciling your files…", "files", { register, twob, names });
  if (data) render(data);
});

$("#run-demo").addEventListener("click", async () => {
  const difficulty = document.querySelector('input[name="difficulty"]:checked').value;
  const seed = Math.max(1, Math.min(99999, parseInt($("#seed").value, 10) || 42));
  const data = await run("Generating a year of invoices and reconciling them…", "demo", { seed, difficulty });
  if (data) render(data);
});

$("#get-samples").addEventListener("click", async () => {
  const files = await run("Preparing sample files…", "samples");
  if (!files) return;
  for (const [name, text] of Object.entries(files)) download(name, text, name.endsWith(".json") ? "application/json" : "text/csv");
  setStatus(`Downloaded ${Object.keys(files).length} sample files. Upload them above to see the format in action.`);
});

function download(name, text, type = "text/csv") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------------------------------------------------------------- render
let state = null;

function render(data) {
  state = {
    data,
    filter: { status: "", diff: "", q: "", sort: "date" },
    pages: { inv: 0, sup: 0, ims: 0 },
  };
  const t = data.totals.itc_paise;
  const atRisk = t.at_risk || 0;
  $("#headline").innerHTML = atRisk > 0
    ? `<span class="amt">${esc(paise(atRisk, true))}</span> of input tax credit in your books isn't backed by <span class="nb">GSTR-2B</span> yet.`
    : `Every invoice in your books is backed by <span class="nb">GSTR-2B</span>.`;
  const p = data.periods;
  const span = p.length ? (p.length === 1 ? period(p[0]) : `${period(p[0])} to ${period(p[p.length - 1])}`) : "";
  $("#subline").textContent =
    `${int.format(data.counts.books)} purchase register entries and ${int.format(data.counts.gstr2b)} GSTR-2B invoices` +
    `${span ? ` for ${span}` : ""}, matched ${data.seconds < 1 ? "in under a second" : `in ${data.seconds.toFixed(1)} seconds`}. Buyer GSTIN ${data.buyer_gstin}.`;

  const fig = [
    ["Claimable now", t.claimable, "matched to GSTR-2B"],
    ["At risk", t.at_risk, "missing, mismatched or unconfirmed"],
    ["In GSTR-2B, not in your books", t.unrecorded, "possibly unclaimed"],
    ["From unknown suppliers", t.suspicious, "check for misuse of your GSTIN"],
    ["Counted twice", t.duplicate, "duplicate book entries"],
  ];
  $("#figures").innerHTML = fig.map(([k, v, h]) =>
    `<div><dt>${esc(k)}</dt><dd>${esc(paise(v || 0, true))}<span class="hint">${esc(h)}</span></dd></div>`).join("");

  renderDistribution();
  renderEvaluation();
  buildFilters();
  renderInvoices();
  renderSuppliers();
  renderIms();
  selectTab("tab-invoices", false);
  const results = $("#results");
  results.hidden = false;
  results.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  $("#headline").setAttribute("tabindex", "-1");
  $("#headline").focus({ preventScroll: true });
}

function statusCounts() {
  const c = {};
  for (const r of state.data.rows) c[r.status] = (c[r.status] || 0) + 1;
  return c;
}

function renderDistribution() {
  const c = statusCounts();
  const max = Math.max(...Object.values(c));
  const total = state.data.rows.length;
  $("#dist").innerHTML = Object.keys(STATUS).filter((k) => c[k]).map((k) =>
    `<li title="${esc(STATUS[k].label)}: ${int.format(c[k])} of ${int.format(total)} rows (${pct(c[k] / total)})">
       <button type="button" data-status="${k}" aria-label="Show ${esc(STATUS[k].label)}: ${c[k]} rows">
         <span class="lab">${esc(STATUS[k].label)}</span>
         <span class="track"><span class="fill" style="width:${(c[k] / max) * 100}%"></span></span>
         <span class="n">${int.format(c[k])}</span>
       </button>
     </li>`).join("");
}
$("#dist").addEventListener("click", (e) => {
  const b = e.target.closest("[data-status]");
  if (!b) return;
  state.filter.status = b.dataset.status;
  state.pages.inv = 0;
  syncChips();
  renderInvoices();
  selectTab("tab-invoices");
  $("#inv-table").scrollIntoView({ block: "start" });
});

function renderEvaluation() {
  const ev = state.data.evaluation;
  $("#eval-panel").hidden = !ev;
  $(".overview").classList.toggle("single", !ev);
  if (!ev) return;
  const e = ev.engine, b = ev.baseline;
  const wrongAuto = (m) => m.auto_match.auto_matched - m.auto_match.correct;
  const rows = [
    ["Invoices matched without a person", pct(e.auto_match.recall), pct(b.auto_match.recall)],
    ["Wrong automatic matches", int.format(wrongAuto(e)), int.format(wrongAuto(b))],
    ["Sent to a person to check", int.format(e.review.sent_to_review), "0"],
    ["“Not in GSTR-2B” flags that were wrong", int.format(e.missing_in_2b.fp), int.format(b.missing_in_2b.fp)],
    ["ITC wrongly shown as at risk", paise(e.itc_wrongly_flagged_missing_paise, true), paise(b.itc_wrongly_flagged_missing_paise, true)],
  ];
  $("#eval-body").innerHTML = rows.map(([k, x, y]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(x)}</td><td>${esc(y)}</td></tr>`).join("");
}

// ---------------------------------------------------------------- invoices
function buildFilters() {
  const c = statusCounts();
  const chips = [["", "All", state.data.rows.length], ...Object.keys(STATUS).filter((k) => c[k]).map((k) => [k, STATUS[k].label, c[k]])];
  $("#status-chips").innerHTML = chips.map(([k, l, n]) =>
    `<button type="button" class="chip" data-status="${k}" aria-pressed="${state.filter.status === k}">${esc(l)}<span class="c">${int.format(n)}</span></button>`).join("");
  const diffs = new Set();
  for (const r of state.data.rows) for (const d of r.differences.split(";")) if (d) diffs.add(d);
  $("#diff-filter").innerHTML = `<option value="">Any</option>` +
    [...diffs].sort().map((d) => `<option value="${d}">${esc(DIFF[d] || d)}</option>`).join("");
  $("#search").value = "";
  $("#sort").value = "date";
}
function syncChips() {
  for (const b of $("#status-chips").querySelectorAll(".chip")) b.setAttribute("aria-pressed", String(b.dataset.status === state.filter.status));
}
$("#status-chips").addEventListener("click", (e) => {
  const b = e.target.closest(".chip");
  if (!b) return;
  state.filter.status = b.dataset.status;
  state.pages.inv = 0;
  syncChips();
  renderInvoices();
});
$("#diff-filter").addEventListener("change", (e) => { state.filter.diff = e.target.value; state.pages.inv = 0; renderInvoices(); });
$("#sort").addEventListener("change", (e) => { state.filter.sort = e.target.value; state.pages.inv = 0; renderInvoices(); });
let searchTimer;
$("#search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.filter.q = e.target.value.trim().toLowerCase(); state.pages.inv = 0; renderInvoices(); }, 150);
});

function filteredRows() {
  const { status, diff, q, sort } = state.filter;
  let rows = state.data.rows.map((r, i) => ({ r, i }));
  if (status) rows = rows.filter(({ r }) => r.status === status);
  if (diff) rows = rows.filter(({ r }) => r.differences.split(";").includes(diff));
  if (q) rows = rows.filter(({ r }) =>
    [r.supplier_name, r.supplier_gstin, r.invoice_no_books, r.invoice_no_2b].some((s) => s.toLowerCase().includes(q)));
  if (sort === "risk") rows.sort((a, b) => Number(b.r.itc_at_risk) - Number(a.r.itc_at_risk));
  return rows;
}

const pair = (a, b, fmt = (x) => esc(x)) => {
  if (a && b && a === b) return fmt(a);
  if (a && b) return `<span class="pair"><span class="b">${fmt(a)}</span><span class="sub p">${fmt(b)}</span></span>`;
  return fmt(a || b);
};
const diffTags = (s) => s.split(";").filter(Boolean)
  .map((d) => `<span class="tag ${INFO_DIFFS.has(d) ? "info" : ""}">${esc(DIFF[d] || d)}</span>`).join("");

function renderInvoices() {
  const rows = filteredRows();
  const page = state.pages.inv;
  const slice = rows.slice(page * PAGE, page * PAGE + PAGE);
  $("#inv-table tbody").innerHTML = slice.length ? slice.map(({ r, i }) => {
    const risk = Number(r.itc_at_risk);
    return `<tr class="clickable" tabindex="0" data-i="${i}" aria-label="Open details for ${esc(r.invoice_no_books || r.invoice_no_2b)}">
      <td>${badge(STATUS, r.status)}</td>
      <td>${esc(r.supplier_name)}<span class="sub">${esc(r.supplier_gstin)}</span></td>
      <td>${pair(r.invoice_no_books, r.invoice_no_2b)}</td>
      <td>${pair(r.date_books, r.date_2b)}</td>
      <td class="num">${pair(r.taxable_books, r.taxable_2b, money)}</td>
      <td>${diffTags(r.differences)}</td>
      <td class="num ${risk ? "" : "zero"}">${risk ? money(r.itc_at_risk) : "–"}</td>
    </tr>`;
  }).join("") : `<tr><td colspan="7" class="empty">No invoices match these filters. Clear the search or pick another status.</td></tr>`;
  pager("#inv-pager", rows.length, page, (p) => { state.pages.inv = p; renderInvoices(); });
}

function pager(sel, n, page, go) {
  const pages = Math.max(1, Math.ceil(n / PAGE));
  const from = n ? page * PAGE + 1 : 0, to = Math.min(n, (page + 1) * PAGE);
  const nav = $(sel);
  nav.innerHTML = `<span>${int.format(from)}–${int.format(to)} of ${int.format(n)}</span>
    <button type="button" data-p="${page - 1}" ${page === 0 ? "disabled" : ""}>Previous</button>
    <button type="button" data-p="${page + 1}" ${page >= pages - 1 ? "disabled" : ""}>Next</button>`;
  nav.onclick = (e) => { const b = e.target.closest("[data-p]"); if (b && !b.disabled) go(Number(b.dataset.p)); };
}

for (const sel of ["#inv-table", "#ims-table"]) {
  const t = $(sel);
  t.addEventListener("click", (e) => { const tr = e.target.closest("tr[data-i]"); if (tr) openDetail(Number(tr.dataset.i)); });
  t.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.matches("tr[data-i]")) { e.preventDefault(); openDetail(Number(e.target.dataset.i)); }
  });
}

// ---------------------------------------------------------------- suppliers
function renderSuppliers() {
  const all = state.data.suppliers;
  const page = state.pages.sup;
  const n = (s) => (s === "0" ? `<span class="zero">0</span>` : esc(s));
  $("#sup-table tbody").innerHTML = all.slice(page * PAGE, page * PAGE + PAGE).map((s) => `<tr>
      <td>${esc(s.supplier_name)}<span class="sub">${esc(s.supplier_gstin)}</span></td>
      <td class="num">${n(s.matched)}</td><td class="num">${n(s.with_differences)}</td>
      <td class="num">${n(s.review)}</td><td class="num">${n(s.missing_in_2b)}</td>
      <td class="num">${n(s.missing_in_books)}</td>
      <td class="num">${Number(s.itc_at_risk) ? `<strong>${money(s.itc_at_risk)}</strong>` : '<span class="zero">–</span>'}</td>
    </tr>`).join("");
  pager("#sup-pager", all.length, page, (p) => { state.pages.sup = p; renderSuppliers(); });
}

// ---------------------------------------------------------------- IMS
function renderIms() {
  const c = state.data.ims;
  $("#ims-counts").innerHTML = ["ACCEPT", "PENDING", "REJECT"].map((k) =>
    `<div><dt>${esc(IMS[k].label)}</dt><dd>${int.format(c[k] || 0)}</dd></div>`).join("");
  const order = { REJECT: 0, PENDING: 1 };
  const rows = state.data.rows.map((r, i) => ({ r, i }))
    .filter(({ r }) => r.ims_suggestion && r.ims_suggestion !== "ACCEPT")
    .sort((a, b) => order[a.r.ims_suggestion] - order[b.r.ims_suggestion] || Number(b.r.tax_2b) - Number(a.r.tax_2b));
  const page = state.pages.ims;
  $("#ims-table tbody").innerHTML = rows.length ? rows.slice(page * PAGE, page * PAGE + PAGE).map(({ r, i }) => `
    <tr class="clickable" tabindex="0" data-i="${i}">
      <td>${badge(IMS, r.ims_suggestion)}</td>
      <td>${esc(r.supplier_name)}<span class="sub">${esc(r.supplier_gstin)}</span></td>
      <td>${esc(r.invoice_no_2b)}<span class="sub">${esc(r.date_2b)}</span></td>
      <td class="num">${money(r.tax_2b)}</td>
      <td>${esc(r.ims_reason.charAt(0).toUpperCase() + r.ims_reason.slice(1))}</td>
    </tr>`).join("") : `<tr><td colspan="5" class="empty">Every GSTR-2B invoice can be accepted.</td></tr>`;
  pager("#ims-pager", rows.length, page, (p) => { state.pages.ims = p; renderIms(); });
}

// ---------------------------------------------------------------- tabs
const tabs = [...document.querySelectorAll('[role="tab"]')];
function selectTab(id, focus = true) {
  for (const t of tabs) {
    const on = t.id === id;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
    $("#" + t.getAttribute("aria-controls")).hidden = !on;
    if (on && focus) t.focus();
  }
}
for (const t of tabs) {
  t.addEventListener("click", () => selectTab(t.id));
  t.addEventListener("keydown", (e) => {
    const i = tabs.indexOf(t);
    if (e.key === "ArrowRight") selectTab(tabs[(i + 1) % tabs.length].id);
    if (e.key === "ArrowLeft") selectTab(tabs[(i - 1 + tabs.length) % tabs.length].id);
  });
}
$("#dl-recon").addEventListener("click", () => download("reconciliation.csv", state.data.csv.reconciliation));
$("#dl-sup").addEventListener("click", () => download("supplier_followups.csv", state.data.csv.suppliers));

// ---------------------------------------------------------------- detail
function openDetail(i) {
  const r = state.data.rows[i];
  const diffs = new Set(r.differences.split(";").filter(Boolean));
  const hasBoth = r.books_entry_id && r.gstr2b_ref;
  const lines = [
    ["Invoice no.", r.invoice_no_books, r.invoice_no_2b, "FORMAT"],
    ["Invoice date", r.date_books, r.date_2b, "DATE"],
    ["Supplier GSTIN", r.books_entry_id ? r.supplier_gstin : "", r.gstr2b_ref ? r.gstr2b_ref.split("|")[1] : "", "GSTIN"],
    ["Taxable value", money(r.taxable_books), money(r.taxable_2b), "AMOUNT"],
    ["Tax", money(r.tax_books), money(r.tax_2b), "AMOUNT"],
    ["Tax type", r.tax_type_books, r.tax_type_2b, "TAX_HEAD"],
    ["Invoice value", money(r.value_books), money(r.value_2b), "AMOUNT ROUNDING"],
    ["GSTR-2B month", "", r.gstr2b_ref ? period(r.gstr2b_ref.split("|")[0]) : "", "LATE"],
  ];
  const differs = (keys, a, b) => hasBoth && a !== b && keys.split(" ").some((k) => diffs.has(k));
  const sentence = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  const scores = r.score ? [
    ["Invoice no.", r.score_invoice], ["Date", r.score_date], ["Amount", r.score_amount], ["GSTIN", r.score_gstin],
  ] : [];
  const risk = Number(r.itc_at_risk), claim = Number(r.itc_claimable);
  $("#detail-body").innerHTML = `<div class="detail">
    <h3 id="detail-title">${esc(r.supplier_name)}</h3>
    <p class="meta">${esc(r.invoice_no_books || r.invoice_no_2b)}${r.books_entry_id ? `, books entry ${esc(r.books_entry_id)}` : ""}</p>
    <div class="row">${badge(STATUS, r.status)} ${diffTags(r.differences)}</div>
    ${r.ims_suggestion || risk || claim ? `<div class="advice">
      ${r.ims_suggestion ? `<p><strong>IMS: ${esc(IMS[r.ims_suggestion].label)}.</strong> ${esc(sentence(r.ims_reason))}.</p>` : ""}
      ${claim ? `<p>ITC claimable: ${money(r.itc_claimable)}</p>` : ""}
      ${risk ? `<p>ITC at risk: <strong>${money(r.itc_at_risk)}</strong></p>` : ""}
    </div>` : ""}
    <table class="side">
      <thead><tr><th scope="col"></th><th scope="col" class="b">Your books</th><th scope="col" class="p">GSTR-2B</th></tr></thead>
      <tbody>${lines.map(([k, a, b, key]) => `<tr class="${differs(key, a, b) ? "diff" : ""}">
        <th scope="row">${esc(k)}</th><td>${esc(a) || "–"}</td><td>${esc(b) || "–"}</td></tr>`).join("")}</tbody>
    </table>
    ${scores.length ? `<div class="score"><h4>Match score ${esc(r.score)}</h4>
      ${scores.map(([k, v]) => `<div class="s"><span>${esc(k)}</span><span class="t"><span class="f" style="width:${Number(v) * 100}%"></span></span><span class="v">${esc(v)}</span></div>`).join("")}
    </div>` : ""}
    <div class="reasons"><h4>Why</h4><ul>${r.reasons.split(" | ").map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
  </div>`;
  const dlg = $("#detail");
  dlg.showModal();
  dlg.scrollTop = 0;
}
$("#detail").addEventListener("click", (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });
