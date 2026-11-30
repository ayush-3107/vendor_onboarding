"use strict";

const STAGES = [
  ["intake", "Intake"], ["completeness", "Completeness"], ["format", "Format checks"],
  ["documents", "Document reading"], ["crossref", "Cross-reference"], ["risk", "Duplicate and risk"], ["decision", "Decision"], ["notify", "Notify vendor"],
];
const COUNTRIES = [["IN", "India"], ["US", "United States"], ["GB", "United Kingdom"], ["DE", "Germany"], ["FR", "France (no rule set)"]];
const DOCS = [["tax_certificate", "Tax registration certificate"], ["incorporation_certificate", "Certificate of incorporation"],
  ["bank_letter", "Bank confirmation letter"], ["w9", "IRS Form W-9"]];

const app = document.getElementById("app");
let cleanup = [];

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (o) => `<span class="badge ${esc((o || "running").toLowerCase())}">${esc(o || "RUNNING")}</span>`;
const ms = (n) => (n == null ? "-" : n < 1000 ? `${n} ms` : `${(n / 1000).toFixed(1)} s`);
const when = (ts) => (ts ? new Date(ts).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "-");

async function api(path, opts) {
  const r = await fetch(path, opts);
  if (!r.ok) {
    let msg = (await r.text()) || r.statusText;
    try {
      const d = JSON.parse(msg).detail;
      msg = Array.isArray(d) ? d.map((x) => x.msg || JSON.stringify(x)).join("; ") : d || msg;
    } catch {}
    throw new Error(msg);
  }
  return r.json();
}
async function uploadFile(file) {
  const fd = new FormData();
  fd.append("file", file);
  const r = await fetch("/api/uploads", { method: "POST", body: fd });
  if (r.status === 404 || r.status === 405) throw new Error("This server has no upload endpoint: it is running the old code. Replace the app/ files, then stop and restart the server.");
  if (!r.ok) { let m = await r.text(); try { m = JSON.parse(m).detail; } catch {} throw new Error(typeof m === "string" ? m : "Upload failed."); }
  return r.json();
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

/* ---------- router ---------- */
function route() {
  cleanup.forEach((f) => f());
  cleanup = [];
  const [path, query] = location.hash.slice(1).split("?");
  const params = new URLSearchParams(query || "");
  const parts = (path || "/").split("/").filter(Boolean);
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === (parts[0] === "new" ? "new" : "dash")));
  window.scrollTo(0, 0);
  const view = !parts.length ? dashboard : parts[0] === "new" ? newSubmission : parts[0] === "run" ? runView : parts[0] === "vendor" ? vendorView : dashboard;
  view(parts[1], params).catch((e) => { app.innerHTML = `<div class="card"><div class="banner err">${esc(e.message)}</div></div>`; });
}
window.addEventListener("hashchange", route);

/* ---------- dashboard ---------- */
async function dashboard() {
  let filter = "";
  app.innerHTML = `
    <div class="page-head"><div><h1>Dashboard</h1><div class="sub">Every onboarding run, its status and reasoning.</div></div>
    <a class="btn primary" href="#/new">New submission</a></div>
    <div class="kpis" id="kpis"></div>
    <div class="split"><div class="card" id="mix"></div><div class="card" id="trend"></div></div>
    <div class="card"><div class="filters" id="filters"></div><div id="table"></div></div>`;
  const filters = document.getElementById("filters");
  filters.innerHTML = [["", "All"], ["APPROVED", "Approved"], ["PENDING", "Pending"], ["REJECTED", "Rejected"]]
    .map(([v, l]) => `<button data-v="${v}" class="${v === filter ? "active" : ""}">${l}</button>`).join("");
  filters.onclick = (e) => {
    if (e.target.dataset.v === undefined) return;
    filter = e.target.dataset.v;
    filters.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.v === filter));
    load();
  };

  async function load() {
    const [s, runs] = await Promise.all([api("/api/stats"), api("/api/runs" + (filter ? `?outcome=${filter}` : ""))]);
    document.getElementById("kpis").innerHTML = [
      ["", s.total, "Total runs"], ["approved", s.approved, "Approved"], ["pending", s.pending, "Pending"],
      ["rejected", s.rejected, "Rejected"], ["", ms(s.avg_ms), "Avg run time"],
    ].map(([c, n, l]) => `<div class="kpi ${c}"><div class="n">${n}</div><div class="l">${l}</div></div>`).join("");

    const done = s.approved + s.pending + s.rejected || 1;
    const pc = (n) => ((n / done) * 100).toFixed(1);
    document.getElementById("mix").innerHTML = `<h2>Outcome mix</h2>
      <div class="bar"><span class="a" style="width:${pc(s.approved)}%"></span><span class="p" style="width:${pc(s.pending)}%"></span><span class="r" style="width:${pc(s.rejected)}%"></span></div>
      <div class="legend"><span><i style="background:#17b26a"></i>Approved ${s.approved}</span><span><i style="background:#f79009"></i>Pending ${s.pending}</span><span><i style="background:#f04438"></i>Rejected ${s.rejected}</span></div>`;

    const counts = Object.fromEntries(s.daily.map((d) => [d.d, d.n]));
    const days = [...Array(14)].map((_, i) => { const d = new Date(); d.setUTCDate(d.getUTCDate() - (13 - i)); return d.toISOString().slice(0, 10); });
    const max = Math.max(1, ...days.map((d) => counts[d] || 0));
    document.getElementById("trend").innerHTML = `<h2>Runs, last 14 days</h2>
      <div class="spark">${days.map((d) => `<div class="${counts[d] ? "has" : ""}" title="${d}: ${counts[d] || 0}" style="height:${((counts[d] || 0) / max) * 100}%"></div>`).join("")}</div>`;

    document.getElementById("table").innerHTML = runs.length
      ? `<div class="table-wrap"><table><thead><tr><th>Run</th><th>Vendor</th><th class="hide-sm">Attempt</th><th>Outcome</th><th>Reasons</th><th class="hide-sm">Time</th><th>Started</th></tr></thead><tbody>${runs.map((r) => `
        <tr class="row" data-id="${r.id}"><td class="mono nw">${r.id}</td>
        <td class="vendor"><b>${esc(r.company_name || "(unnamed)")}</b><div class="sub mono">${r.vendor_id} · ${esc(r.country || "")}</div></td>
        <td class="nw hide-sm">${r.attempt}</td><td class="nw">${r.status === "RUNNING" ? badge("RUNNING") : r.status === "ERROR" ? badge("ERROR") : badge(r.outcome)}</td>
        <td class="reasons">${[...new Set(r.reasons.map((x) => x.code))].map((c) => `<span class="chip ${r.reasons.find((x) => x.code === c).severity}">${c}</span>`).join("") || '<span class="sub">-</span>'}</td>
        <td class="nw hide-sm">${ms(r.duration_ms)}</td><td class="nw">${when(r.started_at)}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">No runs yet. <a href="#/new">Create a submission</a> and watch it run.</div>`;
    document.querySelectorAll("tr.row").forEach((tr) => (tr.onclick = () => (location.hash = `#/run/${tr.dataset.id}`)));
  }
  await load();
  const t = setInterval(() => load().catch(() => {}), 4000);
  cleanup.push(() => clearInterval(t));
}

/* ---------- new submission ---------- */
const field = (id, label, type = "text", ph = "") => `<label class="f"><span>${label}</span><input type="${type}" id="${id}" placeholder="${ph}" autocomplete="off"></label>`;
const countrySelect = (id, label) => `<label class="f"><span>${label}</span><select id="${id}"><option value=""></option>${COUNTRIES.map(([c, n]) => `<option value="${c}">${n}</option>`).join("")}</select></label>`;

async function newSubmission(_, params) {
  const vendorId = params.get("vendor");
  const samples = await api("/api/samples");
  let mode = "form";
  app.innerHTML = `
    <div class="page-head"><div><h1>${vendorId ? "Resubmit" : "New vendor submission"}</h1>
    <div class="sub">${vendorId ? "Update the details and re-run the full pipeline." : "Fill the form, load a sample, or upload a JSON file."}</div></div></div>
    <div id="banner"></div>
    <div class="card">
      <div class="toolbar">
        <select id="sample"><option value="">Load a sample vendor...</option>${samples.map((s) => `<option value="${s.key}">${esc(s.name)}  [${s.expected}${s.requires_gemini ? ", best with Gemini" : ""}]</option>`).join("")}</select>
        <label class="btn small">Upload JSON<input type="file" id="file" accept=".json,application/json" hidden></label>
        <div class="seg" style="margin-left:auto"><button id="m-form" class="active">Form</button><button id="m-json">JSON</button></div>
      </div>
      <div id="sample-desc" class="hint" style="margin:-6px 0 14px"></div>
      <div id="form-view">
        <div class="fieldset"><h2>Company</h2><div class="grid2">${field("company_name", "Company name")}${countrySelect("country", "Country of registration")}${field("tax_id", "Tax ID (GSTIN / EIN / VAT)")}</div></div>
        <div class="fieldset"><h2>Address</h2><div class="grid2">${field("address.line1", "Address line 1")}${field("address.city", "City")}${field("address.postal_code", "Postal code")}</div></div>
        <div class="fieldset"><h2>Contact</h2><div class="grid2">${field("contact.name", "Contact name")}${field("contact.email", "Contact email", "email")}${field("contact.phone", "Phone")}</div></div>
        <div class="fieldset"><h2>Bank</h2><div class="grid2">${field("bank.account_holder_name", "Account holder name")}${field("bank.bank_name", "Bank name")}${countrySelect("bank.bank_country", "Bank country")}${field("bank.account_number", "Account number")}${field("bank.routing_code", "Routing code (IFSC / ABA)")}${field("bank.iban", "IBAN")}</div></div>
        <div class="fieldset"><h2>Documents</h2><div class="hint" style="margin:-4px 0 8px">Tick what you are providing. Attach a PDF or image and Gemini reads it and cross-checks it against the form (5 MB max).</div>
          <div class="doc-rows">${DOCS.map(([k, l]) => `<div class="doc-row" data-doc="${k}"><label class="dr-check"><input type="checkbox"> ${l}</label><span class="dr-file sub">No file</span>
            <label class="btn small">Attach file<input type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/*" hidden></label><button type="button" class="btn ghost small dr-clear" hidden>Remove</button><div class="dr-err" hidden></div></div>`).join("")}</div></div>
      </div>
      <div id="json-view" hidden><textarea class="json" id="json" spellcheck="false"></textarea></div>
      <div class="actions"><button class="btn primary" id="submit">${vendorId ? "Resubmit and run" : "Submit and run"}</button><a class="btn" href="#/">Cancel</a></div>
    </div>`;

  const $id = (id) => document.getElementById(id);
  const get = (obj, path) => path.split(".").reduce((o, k) => (o == null ? o : o[k]), obj);
  const paths = [...app.querySelectorAll("#form-view [id]")].map((e) => e.id);
  let files = {};
  const rowEl = (k) => app.querySelector(`.doc-row[data-doc="${k}"]`);
  function showFile(k) {
    const row = rowEl(k), f = files[k];
    row.querySelector(".dr-file").textContent = f ? f.filename : "No file";
    row.querySelector(".dr-clear").hidden = !f;
  }
  function rowError(k, msg) {
    const el = rowEl(k).querySelector(".dr-err");
    el.textContent = msg || "";
    el.hidden = !msg;
  }
  DOCS.forEach(([k]) => {
    const row = rowEl(k);
    row.querySelector("input[type=file]").onchange = async (e) => {
      const file = e.target.files[0];
      if (!file) return;
      row.querySelector(".dr-file").textContent = "Uploading...";
      rowError(k, "");
      try {
        const up = await uploadFile(file);
        files[k] = { file_id: up.file_id, filename: up.filename };
        row.querySelector("input[type=checkbox]").checked = true;
      } catch (err) { rowError(k, err.message); }
      showFile(k);
      e.target.value = "";
    };
    row.querySelector(".dr-clear").onclick = () => { delete files[k]; rowError(k, ""); showFile(k); };
  });

  function fill(p) {
    paths.forEach((id) => { $id(id).value = get(p, id) ?? ""; });
    const have = new Set(p.documents || []);
    files = {};
    (p.files || []).forEach((f) => { if (f.declared_type && f.file_id) { files[f.declared_type] = { file_id: f.file_id, filename: f.filename }; have.add(f.declared_type); } });
    DOCS.forEach(([k]) => { rowEl(k).querySelector("input[type=checkbox]").checked = have.has(k); showFile(k); });
  }
  function read() {
    const out = { address: {}, contact: {}, bank: {}, documents: [], files: [] };
    paths.forEach((id) => {
      const v = $id(id).value.trim() || null;
      if (id.includes(".")) { const [a, b] = id.split("."); out[a][b] = v; } else out[id] = v;
    });
    DOCS.forEach(([k]) => {
      if (rowEl(k).querySelector("input[type=checkbox]").checked) out.documents.push(k);
      if (files[k]) out.files.push({ file_id: files[k].file_id, filename: files[k].filename, declared_type: k });
    });
    return out;
  }
  function setMode(m) {
    if (m === "json") $id("json").value = JSON.stringify(read(), null, 2);
    else if (mode === "json") fill(JSON.parse($id("json").value));
    mode = m;
    $id("form-view").hidden = m !== "form"; $id("json-view").hidden = m !== "json";
    $id("m-form").classList.toggle("active", m === "form"); $id("m-json").classList.toggle("active", m === "json");
  }
  const banner = (msg, err) => ($id("banner").innerHTML = msg ? `<div class="banner ${err ? "err" : ""}">${esc(msg)}</div>` : "");

  $id("m-form").onclick = () => { try { setMode("form"); banner(""); } catch { banner("The JSON is not valid, fix it before switching back.", true); } };
  $id("m-json").onclick = () => setMode("json");
  $id("sample").onchange = async (e) => {
    if (!e.target.value) { $id("sample-desc").textContent = ""; return; }
    let s;
    try { s = await api(`/api/samples/${e.target.value}`); } catch (err) { banner(err.message, true); window.scrollTo(0, 0); return; }
    banner("");
    fill(s.payload); if (mode === "json") $id("json").value = JSON.stringify(s.payload, null, 2);
    $id("sample-desc").textContent = `${s.description} Expected outcome: ${s.expected}.`;
  };
  $id("file").onchange = async (e) => {
    try { const p = JSON.parse(await e.target.files[0].text()); fill(p.payload || p); banner(""); }
    catch { banner("Could not read that file as JSON.", true); }
  };

  if (vendorId) {
    const { vendor, runs } = await api(`/api/vendors/${vendorId}`);
    fill(vendor.payload || {});
    banner(`Resubmitting for ${vendor.company_name} (${vendorId}), attempt ${runs.length + 1}. The pipeline re-runs from the top, and this vendor's own record is not treated as a duplicate.`);
  }

  $id("submit").onclick = async () => {
    let payload;
    try { payload = mode === "json" ? JSON.parse($id("json").value) : read(); } catch { banner("The JSON is not valid.", true); return; }
    $id("submit").disabled = true;
    try {
      const r = await post("/api/submissions", { payload, vendor_id: vendorId });
      location.hash = `#/run/${r.run_id}`;
    } catch (err) { banner(err.message, true); $id("submit").disabled = false; }
  };
}

/* ---------- live run view ---------- */
async function runView(runId) {
  const run = await api(`/api/runs/${runId}`);
  app.innerHTML = `
    <div class="page-head"><div><h1 id="title">${esc(run.company_name || "Run")}</h1>
      <div class="sub"><span class="mono">${run.id}</span> · <a href="#/vendor/${run.vendor_id}">${run.vendor_id}</a> · attempt ${run.attempt}</div></div>
      <div id="head-badge">${badge("RUNNING")}</div></div>
    <div class="run-grid">
      <ol class="stepper" id="stepper">${STAGES.map(([k, t]) => `<li id="s-${k}"><span class="dot"></span>${t}<span class="t"></span></li>`).join("")}</ol>
      <div id="log"></div>
    </div>`;
  const log = document.getElementById("log");
  const starts = {};
  const counts = {};
  const ICON = { pass: "✓", fail: "✕", info: "i" };

  const es = new EventSource(`/api/runs/${runId}/stream`);
  cleanup.push(() => es.close());

  es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    if (e.type === "stage_start") {
      starts[e.stage] = new Date(e.ts);
      counts[e.stage] = 0;
      const li = document.getElementById(`s-${e.stage}`);
      li.className = "running";
      log.insertAdjacentHTML("beforeend", `<section class="stage" id="st-${e.stage}"><header><h3>${esc(e.title)}</h3><span class="count"></span></header><ul class="checks"></ul></section>`);
      document.getElementById(`st-${e.stage}`).scrollIntoView({ behavior: "smooth", block: "nearest" });
    } else if (e.type === "check") {
      counts[e.stage]++;
      const ul = document.querySelector(`#st-${e.stage} .checks`);
      ul.insertAdjacentHTML("beforeend", `<li class="${e.status}"><span class="ico">${ICON[e.status]}</span><span class="nm">${esc(e.name)}</span><span class="msg">${esc(e.message)}</span></li>`);
      document.querySelector(`#st-${e.stage} .count`).textContent = `${counts[e.stage]} check${counts[e.stage] === 1 ? "" : "s"}`;
    } else if (e.type === "stage_end") {
      const li = document.getElementById(`s-${e.stage}`);
      li.className = e.status;
      li.querySelector(".dot").textContent = e.status === "ok" ? "✓" : "!";
      li.querySelector(".t").textContent = starts[e.stage] ? ms(new Date(e.ts) - starts[e.stage]) : "";
    } else if (e.type === "decision") {
      document.getElementById("head-badge").innerHTML = badge(e.outcome);
      log.insertAdjacentHTML("beforeend", `<div class="card decision ${e.outcome.toLowerCase()}" id="decision">
        <div class="top">${badge(e.outcome)}<h2 style="margin:0">${esc(e.summary)}</h2></div>
        ${e.reasons.map((r) => `<div class="reason"><div><span class="chip ${r.severity}">${r.code}</span></div><div><div class="ttl">${esc(r.title)}</div><div class="sub">${esc(r.message)}</div></div></div>`).join("")}
      </div>`);
      document.getElementById("decision").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } else if (e.type === "email") {
      log.insertAdjacentHTML("beforeend", `<div class="card" id="email"><h2>Email to vendor <span class="chip">outbox, not sent</span></h2>
        <div class="email-meta">To: ${esc(e.to)} · Drafted by: ${esc(e.generated_by)}</div>
        <div class="mono" style="margin-bottom:8px;font-size:13px"><b>${esc(e.subject)}</b></div><div class="email-body">${esc(e.body)}</div></div>`);
    } else if (e.type === "error") {
      log.insertAdjacentHTML("beforeend", `<div class="banner err">Pipeline error: ${esc(e.message)}</div>`);
      document.getElementById("head-badge").innerHTML = badge("ERROR");
    } else if (e.type === "done") {
      const pending = e.outcome === "PENDING";
      log.insertAdjacentHTML("beforeend", `<div class="actions">${pending ? `<a class="btn primary" href="#/new?vendor=${run.vendor_id}">Resubmit with fixes</a>` : ""}<a class="btn" href="#/vendor/${run.vendor_id}">Vendor record</a><a class="btn" href="#/new">New submission</a><a class="btn ghost" href="#/">Dashboard</a></div>`);
    }
  };
  es.addEventListener("end", () => es.close());
  es.onerror = () => es.close();
}

/* ---------- vendor page ---------- */
async function vendorView(id) {
  const { vendor, runs, outbox } = await api(`/api/vendors/${id}`);
  const p = vendor.payload || {};
  app.innerHTML = `
    <div class="page-head"><div><h1>${esc(vendor.company_name || id)}</h1><div class="sub"><span class="mono">${vendor.id}</span> · ${esc(vendor.country || "")} · ${vendor.source === "seed" ? "existing vendor (seeded)" : "submitted via this tool"}</div></div>
      <div style="display:flex;gap:10px;align-items:center">${badge(vendor.status)}${vendor.status === "PENDING" ? `<a class="btn primary" href="#/new?vendor=${vendor.id}">Resubmit with fixes</a>` : ""}</div></div>
    <div class="split">
      <div class="card"><h2>Attempts</h2>${runs.length ? `<div class="table-wrap"><table><thead><tr><th>Attempt</th><th>Run</th><th>Outcome</th><th>Reasons</th><th>Started</th></tr></thead><tbody>${runs.map((r) => `
        <tr class="row" data-id="${r.id}"><td class="nw">${r.attempt}</td><td class="mono nw">${r.id}</td><td class="nw">${badge(r.outcome || r.status)}</td>
        <td class="reasons">${[...new Set(r.reasons.map((x) => x.code))].map((c) => `<span class="chip">${c}</span>`).join("") || "-"}</td><td class="nw">${when(r.started_at)}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">No runs for this vendor.</div>'}</div>
      <div class="card"><h2>Details</h2><dl class="kv"><dt>Tax ID</dt><dd class="mono">${esc(vendor.tax_id || "-")}</dd>
        <dt>Contact</dt><dd>${esc(p.contact?.name || "-")}<div class="sub">${esc(p.contact?.email || "")}</div></dd>
        <dt>Bank holder</dt><dd>${esc(p.bank?.account_holder_name || "-")}</dd><dt>Documents</dt><dd>${(p.documents || []).map((d) => `<span class="chip">${esc(d)}</span>`).join("") || "-"}</dd>
        <dt>Uploaded files</dt><dd>${(p.files || []).map((f) => `<div class="mono">${esc(f.filename)} <span class="sub">(${esc(f.declared_type)})</span></div>`).join("") || "-"}</dd></dl></div>
    </div>
    <div class="card"><h2>Outbox</h2>${outbox.length ? outbox.map((m) => `<div class="mail"><div class="email-meta">${when(m.created_at)} · To: ${esc(m.to_email)} · Drafted by: ${esc(m.generated_by)} · run <a class="mono" href="#/run/${m.run_id}">${m.run_id}</a></div>
      <div style="font-weight:600;margin-bottom:6px">${esc(m.subject)}</div><div class="email-body">${esc(m.body)}</div></div>`).join("") : '<div class="empty">No emails for this vendor.</div>'}</div>
    ${vendor.payload ? `<div class="card"><h2>Latest submission payload</h2><pre class="json">${esc(JSON.stringify(vendor.payload, null, 2))}</pre></div>` : ""}`;
  document.querySelectorAll("tr.row").forEach((tr) => (tr.onclick = () => (location.hash = `#/run/${tr.dataset.id}`)));
}

/* ---------- chrome ---------- */
(async function init() {
  try {
    const h = await api("/api/health");
    const pill = document.getElementById("llm-pill");
    pill.className = "pill " + (h.gemini ? "on" : "off");
    pill.textContent = h.gemini ? `Gemini: ${h.model}` : "Gemini: no API key (fallbacks on)";
    if (!(h.features || []).includes("uploads")) {
      document.body.insertAdjacentHTML("afterbegin", `<div class="banner err" style="border-radius:0;margin:0;text-align:center"><b>The server is running old code</b> (no document-upload support). Replace the app/ files with the new ones, then stop the server (Ctrl+C) and start it again.</div>`);
    }
  } catch {}
  const resetBtn = document.getElementById("reset-btn");
  let resetNeedsToken = false;
  try { const h2 = await api("/api/health"); resetBtn.hidden = !h2.reset_enabled; resetNeedsToken = h2.reset_needs_token; } catch {}
  resetBtn.onclick = async () => {
    if (!confirm("Clear all runs and reset to the seeded sample vendors?")) return;
    const headers = { "Content-Type": "application/json" };
    if (resetNeedsToken) {
      const t = prompt("Reset token:");
      if (!t) return;
      headers["X-Reset-Token"] = t;
    }
    try {
      await api("/api/demo/reset", { method: "POST", headers, body: "{}" });
      location.hash = "#/";
      route();
    } catch (e) { alert(e.message); }
  };
  route();
})();