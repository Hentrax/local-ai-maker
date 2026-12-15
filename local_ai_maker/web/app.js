"use strict";
// Local AI Maker: one page, five views. No framework, no network: everything comes from 127.0.0.1.
// Text that comes from a template or a model is only ever put in the page with textContent (see h()).

const $ = (id) => document.getElementById(id);
// replaceChildren() writes "null" for a null child: skip empty children, as h() does.
const _replaceChildren = Element.prototype.replaceChildren;
Element.prototype.replaceChildren = function (...kids) { return _replaceChildren.apply(this, kids.flat(Infinity).filter((k) => k != null && k !== false)); };
const native = () => (window.pywebview && window.pywebview.api) || null;

// ---------- small helpers ----------
const ICONS = {
  wand: '<path d="M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8 19 13M17.8 6.2 19 5M3 21l9-9M12.2 6.2 11 5"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="9" cy="9" r="1.6"/><path d="m21 15-5-5L5 21"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  check: '<path d="m5 12 5 5L20 7"/>', x: '<path d="M18 6 6 18M6 6l12 12"/>',
  upload: '<path d="M12 16V4m0 0-4 4m4-4 4 4M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>',
  download: '<path d="M12 4v12m0 0-4-4m4 4 4-4M4 20h16"/>',
  key: '<circle cx="7.5" cy="15.5" r="3.5"/><path d="m10 13 9-9m-3 3 2 2m-4 0 2 2"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>', play: '<path d="m8 5 11 7-11 7z"/>',
  left: '<path d="m15 18-6-6 6-6"/>', right: '<path d="m9 18 6-6-6-6"/>',
  chip: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  text: '<path d="M4 6h16M4 12h10M4 18h14"/>', film: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  tool: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>', alert: '<path d="M12 9v4m0 4h.01M10.3 3.9 2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", "i"); svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = ICONS[name] || "";            // static strings from the table above, never user text
  return svg;
}
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}
const btn = (label, props, ic) => h("button", props, ic ? icon(ic) : null, label);

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail || {};
    throw new Error((d.message || res.statusText) + (d.action ? " " + d.action : ""));
  }
  return data;
}
function banner(msg, kind) {
  const b = $("banner");
  b.textContent = msg || ""; b.hidden = !msg; b.className = "banner" + (kind ? " " + kind : "");
}
function fmtBytes(n) {
  if (!n) return "0 B";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)) + " " + u[i];
}
function fmtEta(s) {
  if (s == null || !isFinite(s)) return "";
  if (s < 10) return "a few seconds left";
  if (s < 60) return Math.round(s / 5) * 5 + " seconds left";
  const m = Math.round(s / 60);
  if (m < 60) return `about ${m} min left`;
  return `about ${Math.floor(m / 60)} h ${m % 60} min left`;
}
function bar(fraction, opts = {}) {
  const el = h("div", { class: "bar" + (opts.big ? " big" : "") + (opts.live ? " live" : "") + (opts.kind ? " " + opts.kind : "") + (fraction == null ? " indeterminate" : ""),
    role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": opts.label || "Progress" }, h("i"));
  if (fraction != null) { el.firstChild.style.width = Math.max(0, Math.min(1, fraction)) * 100 + "%"; el.setAttribute("aria-valuenow", Math.round(fraction * 100)); }
  return el;
}
function pill(text, kind) { return h("span", { class: "pill" + (kind ? " " + kind : "") }, text); }
function notice(kind, title, detail, ic) {
  return h("div", { class: "notice " + kind, role: kind === "bad" ? "alert" : null }, icon(ic || (kind === "ok" ? "check" : "alert")),
    h("div", null, h("strong", { text: title }), detail ? h("span", { text: detail }) : null));
}

// Every external link opens in the system browser, never inside the application window.
document.addEventListener("click", (e) => {
  const a = e.target.closest && e.target.closest("a[href]");
  if (!a || !/^https:\/\//.test(a.getAttribute("href"))) return;
  e.preventDefault();
  api("/api/open-url", { url: a.getAttribute("href") }).catch((err) => banner(err.message));
});

// ---------- navigation ----------
const NAV = { create: ["wand", "Create"], gallery: ["image", "Gallery"], settings: ["gear", "Settings"], log: ["list", "Log"] };
let current = "create";
let setupNeeded = false;
for (const b of document.querySelectorAll("#nav button")) {
  const [ic, label] = NAV[b.dataset.view];
  b.append(icon(ic), h("span", { text: label }));
  b.onclick = () => show(b.dataset.view);
}
function show(name) {
  current = name;
  const target = setupNeeded && name === "create" ? "setup" : name;
  for (const v of ["setup", "create", "gallery", "settings", "log"]) $("view-" + v).hidden = v !== target;
  for (const b of document.querySelectorAll("#nav button")) {
    const on = b.dataset.view === name;
    b.classList.toggle("active", on);
    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  banner("");
  if (target === "setup") startSetup();
  if (name === "gallery") loadGallery();
  if (name === "settings") loadSettings();
  if (name === "log") loadLog();
}
function lockNav(locked) {
  setupNeeded = locked;
  for (const b of document.querySelectorAll("#nav button")) b.disabled = locked && b.dataset.view === "gallery";
}

// ================= SETUP: one thing per screen =================
// Screen 1: the minimum requirements, nothing else. Screen 2: the engines to install.
const S = { built: false, data: null, job: null, timer: null, finished: false, screen: "", advance: null };

async function startSetup() {
  S.built = true;
  try { S.data = await api("/api/setup/status"); } catch (e) { return banner(e.message); }
  if (S.data.mode !== "installer" || !S.data.needs_setup) {
    if (!S.job || S.job.state !== "done") { lockNav(false); show("create"); return; }
  }
  lockNav(true);
  try { S.job = await api("/api/setup/progress"); } catch { /* idle */ }
  if (S.job && S.job.state !== "idle") return showInstallScreen();      // already running, or just finished
  showCheckScreen();
}

function useOwn() {
  api("/api/setup/own", { own: true }).then(() => { lockNav(false); show("settings"); banner("Point Local AI Maker to your ComfyUI and llama.cpp below.", "info"); }).catch((e) => banner(e.message));
}

// ---- screen 1: the requirements ----
function showCheckScreen() {
  clearTimeout(S.advance);
  S.screen = "check";
  const d = S.data, rows = (d.machine && d.machine.rows) || [], ok = !d.blocked;
  const warnings = (d.verdict && d.verdict.warnings) || [];
  const list = h("div", { class: "checks" }, rows.map((r) => h("div", { class: "check-row " + (r.ok ? "ok" : "bad") },
    icon(r.ok ? "check" : "x"), h("div", { class: "grow" }, h("strong", { text: r.label }), h("div", { class: "muted", text: `${r.found}  ·  needs ${r.need}` })))));
  $("view-setup").replaceChildren(
    h("div", { class: "stage" },
      h("div", { class: "hero " + (ok ? "ok" : "bad") }, icon(ok ? "check" : "alert")),
      h("h1", { id: "h-setup", text: ok ? "Your computer is ready" : "This computer can't run Local AI Maker yet" }),
      h("p", { class: "muted", text: !ok ? "The installation stops here. Fix the points marked below, then check again."
        : warnings.length ? "It meets the minimum requirements, but it is not the tested configuration (Nvidia RTX 40 or 50 series)."
        : "It meets every minimum requirement. Setting up the engines next." }),
      ok && warnings.length ? h("div", { class: "notice warn", role: "status" }, icon("alert"), h("div", null, warnings.map((w) => h("div", { text: w })))) : null,
      ok ? null : h("div", { class: "notice bad", role: "alert" }, icon("alert"), h("div", null, d.verdict.problems.map((p) => h("div", { text: p })))),
      list,
      ok && warnings.length ? h("div", { class: "row center" }, btn("Continue", { class: "primary", onclick: showInstallScreen }, "check")) : null,
      !ok && d.test_mode ? h("div", { class: "row center" }, btn("Continue anyway (test mode)", { onclick: showInstallScreen }, "alert")) : null,
      ok ? null : h("div", { class: "row center" }, btn("Check again", { class: "primary", onclick: async () => { S.data = await api("/api/setup/status?refresh=true"); showCheckScreen(); } }, "check")),
      ok ? null : h("p", { class: "muted" }, "Already have ComfyUI and llama.cpp? ", btn("Use my own installation", { class: "link", onclick: useOwn }))));
  if (ok && !warnings.length) S.advance = setTimeout(showInstallScreen, 2200);   // a warning waits to be read
}

// ---- screen 2: the engines ----
const COMP_ICON = { system: "tool", text: "text", engine: "film", editing: "tool" };

function stepsOf(c) { return c.steps.map((s) => (S.job && S.job.steps.find((x) => x.id === s.id)) || null); }

// One line can cover several installer steps (ComfyUI and its environment): fold them into one.
function lineState(c) {
  const jobs = stepsOf(c), known = jobs.filter(Boolean);
  if (c.state === "done" || (known.length === c.steps.length && known.every((s) => s.state === "done" || s.state === "skipped"))) return { kind: "done" };
  if (known.some((s) => s.state === "error")) return { kind: "error" };
  const total = c.steps.reduce((n, s) => n + s.size, 0);
  const done = c.steps.reduce((n, s, i) => n + (jobs[i] ? (jobs[i].state === "done" || jobs[i].state === "skipped" ? s.size : jobs[i].done) : 0), 0);
  const running = known.find((s) => s.state === "running");
  // Downloaded, now unpacking and installing (no byte progress): an animated bar, not a full one that looks stuck.
  if (running && running.quiet_s > 4) return { kind: "running", fraction: null, unpacking: true };
  if (running) return { kind: "running", fraction: total ? done / total : null, done, total, speed: running.speed, eta: running.eta_s };
  return { kind: S.job && S.job.state === "running" ? "waiting" : "todo" };
}

function lineView(c) {
  const st = lineState(c);
  const badge = { done: pill("Installed", "ok"), error: pill("Failed", "bad"), waiting: pill("Waiting"), todo: pill("To install"),
    running: pill(st.fraction != null ? Math.round(st.fraction * 100) + "%" : "Installing", "accent") }[st.kind];
  const small = [c.version, c.size ? fmtBytes(c.size) : ""].filter(Boolean).join("  ·  ");
  return h("div", { class: "line " + st.kind },
    h("div", { class: "ic" }, icon(st.kind === "done" ? "check" : COMP_ICON[c.id] || "tool")),
    h("div", { class: "grow" }, h("div", { class: "name", text: c.name }),
      st.kind === "running" ? h("div", { class: "meter" }, bar(st.fraction, { live: true, label: c.name }),
        h("div", { class: "stat", text: st.unpacking ? "Unpacking and installing, this can take a few minutes..." : [st.total ? `${fmtBytes(st.done)} / ${fmtBytes(st.total)}` : "", st.speed ? fmtBytes(st.speed) + "/s" : "", fmtEta(st.eta)].filter(Boolean).join("  ·  ") }))
        : h("div", { class: "faint", text: small })),
    badge);
}

function showInstallScreen() {
  clearTimeout(S.advance);
  S.screen = "install";
  S.list = h("div", { class: "lines" });
  S.overall = h("div", { class: "overall", hidden: true });
  S.error = h("div", { hidden: true });
  S.actions = h("div", { class: "row center" });
  S.logBox = h("pre"); S.logWrap = h("details", { class: "log" }, h("summary", { text: "Show details" }), S.logBox);
  $("view-setup").replaceChildren(h("div", { class: "stage" },
    h("h1", { id: "h-setup", text: "Setting up your engines" }),
    h("p", { class: "muted", text: S.data.components.some((c) => c.id === "system" && c.state === "todo")
      ? "Installed once, in your user folder, and you can stop and resume at any time. Only the Microsoft Visual C++ libraries go into Windows itself: Windows will ask for your permission."
      : "Installed once, in your user folder. Nothing is installed system-wide, and you can stop and resume at any time." }),
    S.list, S.overall, S.error, S.actions, S.logWrap));
  renderInstall();
  pollSetup();
}

function renderInstall() {
  if (S.screen !== "install") return;
  const d = S.data, job = S.job, running = job && job.state === "running";
  S.list.replaceChildren(...d.components.map(lineView));
  S.overall.hidden = !job || job.state === "idle";
  if (!S.overall.hidden) {
    const f = job.total ? job.done / job.total : null;
    S.overall.replaceChildren(
      h("div", { class: "row spread" }, h("strong", { text: job.state === "done" ? "Everything is installed" : job.state === "error" ? "Installation stopped" : job.state === "stopped" ? "Paused" : "Installing" }),
        h("span", { class: "stat", text: [job.total ? `${fmtBytes(job.done)} of ${fmtBytes(job.total)}` : "", running ? fmtEta(job.eta_s) : ""].filter(Boolean).join("  ·  ") })),
      bar(job.state === "done" ? 1 : f, { big: true, live: running, kind: job.state === "error" ? "bad" : job.state === "done" ? "ok" : "", label: "Overall installation" }));
  }
  S.error.hidden = !(job && job.state === "error");
  if (!S.error.hidden) S.error.replaceChildren(notice("bad", job.error.message, job.error.hint || "Check your connection and press Retry: the installer resumes where it stopped.", "alert"));
  S.logBox.textContent = job ? job.log.join("\n") : "";
  S.logWrap.hidden = !job || !job.log.length;
  const finished = job && job.state === "done" && d.components.every((c) => c.state === "done");
  let act;
  if (finished) act = btn("Start creating", { class: "primary big", onclick: () => { S.job = null; lockNav(false); show("create"); } }, "wand");
  else if (running) act = btn("Stop", { onclick: () => api("/api/setup/stop", {}) }, "stop");
  else if (job && job.state === "error") act = btn("Retry", { class: "primary big", onclick: install }, "download");
  else act = btn(job && job.state === "stopped" ? "Resume" : `Install (${fmtBytes(d.total_bytes)})`, { class: "primary big", onclick: install }, "download");
  const key = act.textContent + running;
  const old = S.actions.firstChild;
  if (!old || old.dataset.key !== key) { act.dataset.key = key; S.actions.replaceChildren(act); }
}

async function install() {
  banner("");
  try { await api("/api/setup/install", {}); } catch (e) { return banner(e.message); }
  S.finished = false;
  pollSetup();
}

function pollSetup() {
  clearInterval(S.timer);
  const tick = async () => {
    try { S.job = await api("/api/setup/progress"); } catch { return; }
    if (S.job.state === "done" && !S.finished) {
      S.finished = true;
      S.data = await api("/api/setup/status?refresh=true");
    }
    renderInstall();
    if (S.job.state !== "running") clearInterval(S.timer);
  };
  S.timer = setInterval(tick, 600);
  tick();
}

// ================= CREATE =================
// Top band: the template, how many, one button. Below: what the template uses, grouped by what it does.
const C = { built: false, summary: null, count: 3, fetchTimer: null, genTimer: null, gen: null, fetchJob: null };
const GROUPS = [["text", "Text", "text"], ["image", "Image", "image"], ["video", "Video", "film"], ["music", "Music", "wand"], ["other", "Other", "layers"]];
const groupOf = (role) => {
  const r = String(role || "").toLowerCase();
  return /llm|text|gguf/.test(r) ? "text" : /image|img|flux|vae|clip/.test(r) ? "image" : /video/.test(r) ? "video" : /music|audio|sound/.test(r) ? "music" : "other";
};

function buildCreate() {
  const v = $("view-create");
  C.countOut = h("output", { id: "count", "aria-live": "polite", text: String(C.count) });
  const step = (d) => () => { C.count = Math.min(20, Math.max(1, C.count + d)); C.countOut.textContent = String(C.count); };
  C.pickLabel = h("span", { class: "pick-name", text: "Choose a template" });
  C.pick = h("button", { class: "pick", id: "pick", onclick: chooseTemplate, title: "Choose a .laim template, or drop one here" }, icon("upload"), C.pickLabel);
  C.genBtn = btn("Create", { id: "gen", class: "primary big", onclick: onMainButton }, "wand");
  C.stopBtn = btn("Stop", { id: "gen-stop", hidden: true, onclick: stopGenerate }, "stop");
  C.band = h("div", { class: "band", id: "drop" },
    h("div", { class: "grow" }, C.pick),
    h("div", { class: "row nowrap" }, h("span", { class: "muted", id: "count-label", text: "Publications" }),
      h("div", { class: "stepper", role: "group", "aria-labelledby": "count-label" }, btn("−", { "aria-label": "One less", onclick: step(-1) }), C.countOut, btn("+", { "aria-label": "One more", onclick: step(1) }))),
    C.stopBtn, C.genBtn);
  for (const ev of ["dragenter", "dragover"]) C.band.addEventListener(ev, (e) => { e.preventDefault(); C.band.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) C.band.addEventListener(ev, (e) => { e.preventDefault(); C.band.classList.remove("over"); });
  C.band.addEventListener("drop", onDrop);
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", (e) => e.preventDefault());
  C.genView = h("div", { class: "card flat", hidden: true });
  C.sheet = h("div", { class: "sheet" });
  C.hint = h("p", { class: "muted center-text", text: "Drop a .laim template on the bar above, or choose one. Nothing is ever posted: you get files and a caption." });
  v.replaceChildren(h("h1", { class: "sr", id: "h-create", text: "Create publications" }), C.band, C.genView, C.hint, C.sheet);
  C.built = true;
  syncGenerate();
}

async function chooseTemplate() {
  const n = native();
  if (n) { const p = await n.pick_file(); if (p) openPath(p); }
  else {
    const input = h("input", { type: "file", accept: ".laim" });
    input.onchange = () => input.files[0] && readDropped(input.files[0]);
    input.click();
  }
}
function onDrop(e) { const f = e.dataTransfer && e.dataTransfer.files[0]; if (f) readDropped(f); }
async function readDropped(file) {
  banner("");
  try { setSummary(await api("/api/template/upload", { name: file.name, text: await file.text() })); }
  catch (e) { banner(e.message); }
}
async function openPath(path) {
  banner("");
  if (!path) return;
  try { setSummary(await api("/api/template/open", { path })); } catch (e) { banner(e.message); }
}
function setSummary(s) { C.summary = s; C.fetchJob = null; C.gen = null; C.genView.hidden = true; renderSheet(); }

const FORMAT_LABEL = { story: "Image", image: "Image", video: "Video", carousel: "Carousel", reel: "Reel" };
const MODEL_STATE = { present: ["Ready", "ok"], absent: ["To download", "warn"], wrong_size: ["Wrong size", "bad"], corrupt: ["Corrupt", "bad"] };

function renderSheet() {
  const s = C.summary, box = C.sheet;
  C.hint.hidden = !!s;
  C.pickLabel.textContent = s ? s.name : "Choose a template";
  C.pick.classList.toggle("chosen", !!s);
  if (!s) { box.replaceChildren(); syncGenerate(); return; }
  const missing = downloadable(s);
  const blocked = s.models.filter(needsLicence);
  const byGroup = {};
  for (const m of s.models) (byGroup[groupOf(m.role)] ||= []).push(m);
  const groups = GROUPS.filter(([id]) => byGroup[id]).map(([id, label, ic]) => h("div", { class: "card group" },
    h("div", { class: "row" }, h("span", { class: "gic" }, icon(ic)), h("h2", { text: label })),
    h("div", { class: "files" }, byGroup[id].map(modelRow))));
  C.fetchNote = h("div", { hidden: true });
  const dl = h("div", { class: "row spread" },
    h("span", { class: "stat", text: missing.length ? `${missing.length} file${missing.length > 1 ? "s" : ""} to download, ${s.missing_gb ?? "?"} GB`
      : blocked.length ? "The other models are on your computer." : "All the models are on your computer." }),
    missing.length ? btn("Stop downloading", { id: "dl-stop", hidden: true, onclick: () => api("/api/models/stop", {}) }, "stop") : null);
  box.replaceChildren(
    h("div", { class: "row spread" }, h("p", { class: "muted", text: s.description || "" }),
      pill(FORMAT_LABEL[s.format] || s.format || "Publication", "accent")),
    s.hardware.problems.length ? notice("warn", "This template asks for more than this computer has.", s.hardware.problems.join(" ")) : null,
    blocked.length ? notice("warn", `${blocked.length === 1 ? "One model needs" : blocked.length + " models need"} a licence accepted on Hugging Face.`,
      "Download models (at the top) takes every other model now. For " + blocked.map((x) => x.file).join(", ") + ": accept the licence on its page, add your Hugging Face token in Settings, then download it.") : null,
    s.setting_problems.length ? notice("warn", "Some paths are not set.", s.setting_problems[0] + " Open Settings to fix it.") : null,
    ...groups, dl, C.fetchNote);
  if (C.fetchJob && C.fetchJob.state === "running") renderFetch(C.fetchJob);
  syncGenerate();
}

// A model that needs a licence: shown before any download, with the two things to do.
const needsLicence = (x) => x.state !== "present" && x.needs_token;
// What "download all" takes: everything missing that can be downloaded now.
const downloadable = (s) => s.models.filter((x) => x.state !== "present" && !x.needs_token);

function modelRow(x) {
  const [label, kind] = needsLicence(x) ? ["Licence to accept", "warn"] : MODEL_STATE[x.state] || [x.state, ""];
  const links = [];
  if (x.hf_url) links.push(h("a", { href: x.hf_url, text: "Model page" }));
  if (x.license_url && x.license_url !== x.hf_url) links.push(h("a", { href: x.license_url, text: "Licence" }));
  if (x.gated && !needsLicence(x)) links.push(h("span", { class: "faint", text: "Gated: its licence must be accepted on its page" }));
  const licence = needsLicence(x) ? h("div", { class: "licence" },
    h("span", { class: "muted", text: "This model has its own licence. Accept it on Hugging Face, then add your Hugging Face token so Local AI Maker can download it." }),
    h("div", { class: "row" }, h("a", { href: x.license_url || x.hf_url, text: "Accept the licence" }),
      btn("Add a token", { class: "small", onclick: () => show("settings") }, "key"))) : null;
  const action = x.state !== "present" && !needsLicence(x)
    ? btn("Download", { class: "small rowdl", onclick: () => startFetch([x.file]) }, "download") : null;
  return h("div", { class: "file", "data-file": x.file },
    h("div", null, h("div", { class: "fn", text: x.file }), h("small", { text: `${x.size_gb ?? "?"} GB` }), links.length ? h("div", { class: "links" }, links) : null,
      licence, h("div", { class: "rowmsg", hidden: true })),
    h("div", { class: "row" }, pill(label, kind), h("span", { class: "dlstate" }), action),
    h("div", { class: "meter", hidden: true }));
}

// The big button of the top band: download what is missing first, then Create.
async function onMainButton() {
  const s = C.summary;
  if (s && downloadable(s).length) return startFetch();
  if (await confirmGenerate()) return startGenerate();
}

// Before a generation: the models take most of the computer for several minutes, say it first.
function confirmGenerate() {
  return new Promise((resolve) => {
    const ok = btn("OK, create", { class: "primary", onclick: () => close(true) }, "wand");
    const cancel = btn("Cancel", { onclick: () => close(false) });
    const d = h("dialog", { class: "confirm", "aria-labelledby": "confirm-title", "aria-describedby": "confirm-text" },
      h("h2", { id: "confirm-title", text: "This needs most of your computer" }),
      h("p", { id: "confirm-text", text: "Creating a publication loads large AI models: for several minutes they use most of the memory " +
        "(RAM) and the graphics card. Close the other programs first, web browsers above all (every open tab takes memory), " +
        "and games or other AI tools." }),
      h("p", { class: "muted", text: "The computer may be slow until it is done." }),
      h("div", { class: "row end" }, cancel, ok));
    function close(value) { d.close(); d.remove(); resolve(value); }
    d.addEventListener("cancel", (e) => { e.preventDefault(); close(false); });   // Escape = Cancel
    document.body.append(d);
    d.showModal();
    ok.focus();
  });
}

async function startFetch(files) {
  banner("");
  try { await api("/api/models/download", files ? { files } : {}); } catch (e) { return banner(e.message); }
  clearInterval(C.fetchTimer);
  C.fetchTimer = setInterval(async () => {
    let job; try { job = await api("/api/models/progress"); } catch { return; }
    C.fetchJob = job;
    renderFetch(job);
    if (job.state === "running") return;
    clearInterval(C.fetchTimer);
    if (job.state === "error" && job.error) banner(job.error.message + (job.error.hint ? " " + job.error.hint : ""));
    try { C.summary = await api("/api/template?verify=true"); renderSheet(); } catch (e) { banner(e.message); }
  }, 600);
}

function renderFetch(job) {
  const running = job.state === "running";
  for (const b of C.sheet.querySelectorAll(".rowdl")) b.disabled = running;
  if ($("dl-stop")) $("dl-stop").hidden = !running;
  for (const st of job.steps || []) {
    const row = C.sheet.querySelector(`[data-file="${CSS.escape(st.id)}"]`);
    if (!row) continue;
    const meter = row.querySelector(".meter");
    if (st.state === "running") {
      const f = st.total ? st.done / st.total : null;
      meter.hidden = false;
      meter.replaceChildren(bar(f, { live: true, label: st.id }),
        h("div", { class: "stat", text: [st.total ? `${fmtBytes(st.done)} / ${fmtBytes(st.total)}` : "", st.speed ? fmtBytes(st.speed) + "/s" : "", fmtEta(st.eta_s)].filter(Boolean).join("  ·  ") }));
    } else meter.hidden = true;
    row.querySelector(".dlstate").textContent = st.state === "done" ? "downloaded" : st.state === "error" ? (st.reason === "licence" ? "licence needed" : "failed") : st.state === "pending" && running ? "waiting" : "";
    const msg = row.querySelector(".rowmsg");
    msg.hidden = !(st.state === "error" && st.message);
    msg.textContent = st.state === "error" ? st.message || "" : "";
    const rb = row.querySelector(".rowdl");
    if (rb && st.state === "error") rb.replaceChildren(icon("download"), "Retry");
  }
  syncGenerate();
  if (!job.steps || !job.steps.length) {                       // the built-in downloader: one overall bar
    C.fetchNote.hidden = !running;
    C.fetchNote.replaceChildren(bar(job.total ? job.done / job.total : null, { live: true, label: "Download" }),
      h("div", { class: "stat", text: job.current ? `${job.current}  ·  ${fmtBytes(job.done)} / ${fmtBytes(job.total)}` : "" }));
  }
}

function syncGenerate() {
  if (!C.genBtn) return;
  const s = C.summary, running = C.gen && C.gen.state === "running";
  const toGet = s ? downloadable(s) : [], blocked = s ? s.models.filter(needsLicence) : [];
  const fetching = C.fetchJob && C.fetchJob.state === "running";
  if (toGet.length) {
    const gb = toGet.reduce((n, x) => n + (x.size || 0), 0) / 1024 ** 3;
    C.genBtn.replaceChildren(icon("download"), `Download models (${gb.toFixed(gb < 10 ? 1 : 0)} GB)`);
  } else C.genBtn.replaceChildren(icon("wand"), "Create");
  C.genBtn.disabled = !s || running || fetching || s.setting_problems.length > 0 || (!toGet.length && blocked.length > 0);
  C.genBtn.title = !s ? "Choose a template first." : !toGet.length && blocked.length ? "Accept the licence of " + blocked.map((x) => x.file).join(", ") + " first." : "";
  C.stopBtn.hidden = !running;
}

async function startGenerate() {
  banner("");
  try { await api("/api/generate", { count: C.count }); } catch (e) { return banner(e.message); }
  clearInterval(C.genTimer);
  const tick = async () => {
    try { C.gen = await api("/api/generate/status"); } catch { return; }
    renderGen(C.gen); syncGenerate();
    if (C.gen.state !== "running") clearInterval(C.genTimer);
  };
  C.genTimer = setInterval(tick, 700);
  tick();
}
async function stopGenerate() { C.stopBtn.disabled = true; await api("/api/generate/stop", {}); setTimeout(() => { C.stopBtn.disabled = false; }, 3000); }

function renderGen(g) {
  C.genView.hidden = g.state === "idle";
  if (g.state === "idle") return;
  const done = g.items.filter((i) => i.state === "done").length, failed = g.items.filter((i) => i.state === "error").length;
  const running = g.items.find((i) => i.state === "running");
  let title;
  if (g.state === "running") title = running ? `Publication ${running.index + 1} of ${g.count}` : `Publication 1 of ${g.count}`;
  else if (g.state === "done") title = `${done} of ${g.count} publication${g.count > 1 ? "s" : ""} ready`;
  else if (g.state === "stopped") title = "Stopped";
  else title = "Nothing was generated";
  const sub = g.state === "running" ? (running ? running.message : g.label) : g.state === "error" ? g.message : "";
  const kids = [
    h("div", { class: "row spread" }, h("div", null, h("div", { class: "big-num", text: title }), sub ? h("div", { class: "muted", "aria-live": "polite", text: sub }) : null),
      g.state === "done" && done ? btn("View in the gallery", { class: "primary", onclick: () => show("gallery") }, "image") : null),
    bar(g.state === "done" ? 1 : g.fraction, { big: true, live: g.state === "running", kind: g.state === "error" ? "bad" : g.state === "done" ? "ok" : "", label: "Generation" }),
    h("div", { class: "chips", "aria-label": "Publications" }, g.items.map((i) => h("span", { class: "chip " + i.state, title: i.state === "error" ? i.error : i.message, text: String(i.index + 1) }))),
  ];
  if (failed) kids.push(h("div", { class: "stat", text: `${failed} failed: ` + g.items.filter((i) => i.state === "error").map((i) => `#${i.index + 1} ${i.error}`).join(" | ") }));
  C.genView.replaceChildren(...kids);
}

// ================= GALLERY =================
async function loadGallery() {
  const v = $("view-gallery");
  let data;
  try { data = await api("/api/gallery"); } catch (e) { return banner(e.message); }
  const items = data.items;
  v.replaceChildren(h("div", { class: "head" }, h("h1", { id: "h-gallery", text: "Gallery" }),
    h("p", { text: "Everything you generated, newest first. The files are in your output folder; nothing is posted anywhere." })),
    items.length ? h("div", { class: "grid" }, items.map(pubCard))
      : h("div", { class: "empty" }, icon("image"), h("strong", { text: "No publication yet" }), h("span", { text: "Generate one from the Create tab and it will appear here." }),
        btn("Go to Create", { class: "primary", onclick: () => show("create") }, "wand")));
}

function fmtDate(iso) { try { return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); } catch { return iso; } }

function pubCard(p) {
  if (p.state === "error") {
    return h("article", { class: "pub" }, h("div", { class: "err" }, icon("alert"), h("strong", { text: " This publication failed" }), h("p", { text: p.error || "No details." })),
      h("div", { class: "body" }, h("div", { class: "muted", text: `${p.template} · ${fmtDate(p.created)}` }),
        btn("Open folder", { onclick: () => openFolder(p.id) }, "folder")));
  }
  const url = (m) => `${p.url_prefix}/${encodeURIComponent(m.name)}`;
  const media = h("div", { class: "media" });
  let idx = 0;
  const dots = h("div", { class: "dots" });
  const draw = () => {
    const m = p.media[idx];
    const el = m.kind === "video" ? h("video", { src: url(m), controls: true, preload: "metadata", playsinline: true, "aria-label": "Video" }) : h("img", { src: url(m), alt: `Slide ${idx + 1} of ${p.media.length}`, loading: "lazy" });
    media.replaceChildren(el);
    if (p.media.length > 1) {
      media.append(btn("", { class: "nav prev", "aria-label": "Previous slide", onclick: () => { idx = (idx + p.media.length - 1) % p.media.length; draw(); } }, "left"),
        btn("", { class: "nav next", "aria-label": "Next slide", onclick: () => { idx = (idx + 1) % p.media.length; draw(); } }, "right"));
      dots.replaceChildren(...p.media.map((_, k) => h("i", { class: k === idx ? "on" : "" })));
      media.append(dots);
    }
  };
  if (p.media.length) draw(); else media.append(h("span", { class: "muted", text: "No media" }));
  const cap = h("div", { class: "cap", text: p.caption || "(no caption)" });
  const more = p.caption && p.caption.length > 160 ? btn("Show all", { class: "link", onclick: (e) => { const o = cap.classList.toggle("open"); e.currentTarget.textContent = o ? "Show less" : "Show all"; } }) : null;
  const copy = btn("Copy caption", { onclick: (e) => copyText(p.caption, e.currentTarget) }, "copy");
  return h("article", { class: "pub" }, media,
    h("div", { class: "body" }, h("div", { class: "muted", text: `${p.template} · ${fmtDate(p.created)}` }), cap, more,
      h("div", { class: "row" }, copy, btn("Open folder", { onclick: () => openFolder(p.id) }, "folder"))));
}

async function copyText(text, button) {
  let ok = false;
  try { await navigator.clipboard.writeText(text); ok = true; }
  catch {
    const t = h("textarea", { style: "position:fixed;opacity:0" }); t.value = text; document.body.append(t); t.select();
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    t.remove();
  }
  const old = button.lastChild.textContent;
  button.lastChild.textContent = ok ? "Copied" : "Copy failed";
  setTimeout(() => { button.lastChild.textContent = old; }, 1500);
}
async function openFolder(id) { try { await api("/api/gallery/open", { id }); } catch (e) { banner(e.message); } }

// ================= SETTINGS =================
const FIELDS = [
  ["comfyui_dir", "ComfyUI folder", "folder"], ["comfyui_python", "ComfyUI Python (python.exe)", "file"],
  ["comfy_models_dir", "ComfyUI models folder", "folder"], ["llama_server", "llama-server.exe", "file"],
  ["gguf_dir", "GGUF models folder", "folder"], ["ffmpeg", "ffmpeg.exe", "file"],
  ["output_dir", "Output folder", "folder"], ["comfy_port", "ComfyUI port (only used to reuse an open instance)", "number"],
  ["reuse_comfy", "Reuse a ComfyUI that is already open on that port", "check"],
  ["check_updates", "Tell me when a newer Local AI Maker or a newer version of a template is available (checked at most once a day; nothing is downloaded or installed)", "check"],
  ["hf_token", "Hugging Face token (optional, for gated models; kept in the system keyring)", "password"],
];
async function loadSettings() {
  const v = $("view-settings");
  let s; try { s = await api("/api/settings"); } catch (e) { return banner(e.message); }
  const own = h("label", { class: "check" }, h("input", { type: "checkbox", id: "f-own_engines", checked: s.own_engines }),
    h("span", null, h("strong", { text: "Use my own ComfyUI and llama.cpp" }), h("br"), h("span", { class: "muted", text: "Local AI Maker will not install anything: the paths below must point to your installations." })));
  const rows = FIELDS.map(([k, label, kind]) => {
    if (kind === "check") return h("label", { class: "check" }, h("input", { type: "checkbox", id: "f-" + k, checked: s[k] }), h("span", { text: label }));
    const ph = k === "hf_token" && s.has_hf_token ? "A token is saved (leave empty to keep it)" : "";
    const input = h("input", { id: "f-" + k, type: kind === "password" ? "password" : kind === "number" ? "number" : "text", value: k === "hf_token" ? "" : s[k] ?? "", placeholder: ph, autocomplete: "off" });
    const pick = kind === "file" || kind === "folder" ? btn("Browse", { onclick: async () => { const n = native(); if (!n) return; const p = kind === "folder" ? await n.pick_folder() : await n.pick_exe(); if (p) input.value = p; } }) : null;
    return h("div", { class: "field" }, h("label", { for: "f-" + k, text: label }), h("div", { class: "row" }, h("div", { class: "grow" }, input), pick));
  });
  const info = h("span", { class: "muted", id: "settings-info" });
  v.replaceChildren(h("div", { class: "head" }, h("h1", { id: "h-settings", text: "Settings" })),
    h("div", { class: "card" }, own, ...rows,
      h("div", { class: "row" }, btn("Save", { class: "primary", onclick: () => saveSettings(info) }, "check"),
        btn("Check for updates", { onclick: () => checkUpdates(info) }), info)));
}
async function saveSettings(info) {
  const body = {};
  for (const [k, , kind] of FIELDS) {
    const el = $("f-" + k);
    if (kind === "check") body[k] = el.checked;
    else if (kind === "number") body[k] = Number(el.value) || 8188;
    else if (k === "hf_token") { if (el.value) body[k] = el.value; }
    else body[k] = el.value.trim();
  }
  body.own_engines = $("f-own_engines").checked;
  try {
    const r = await api("/api/settings", body);
    info.textContent = r.problems.length ? r.problems.join(" ") : "Saved.";
    const st = await api("/api/setup/status");
    lockNav(st.mode === "installer" && st.needs_setup);
  } catch (e) { banner(e.message); }
}

// ================= UPDATES (notifications only: nothing is downloaded or installed) =================
function showUpdates(u) {
  const box = $("updates"), lines = [];
  if (u.app) lines.push(h("div", null, `Local AI Maker ${u.app.version} is available`, u.app.url ? [" - ", h("a", { href: u.app.url, text: "see the release" })] : null));
  for (const t of u.templates || []) {
    lines.push(h("div", null, `A newer version of ${t.name} is available`, " - ", h("a", { href: t.url, text: "get it" }),
      t.needs_reader_update ? " (update Local AI Maker first)" : null));
  }
  box.replaceChildren(...lines);
  box.hidden = !lines.length;
}
async function loadUpdates() { try { showUpdates(await api("/api/updates")); } catch { /* silent */ } }
async function checkUpdates(info) {
  info.textContent = "Checking...";
  try {
    const u = await api("/api/updates/check", {});
    showUpdates(u);
    info.textContent = !u.ok ? "Could not reach the update server." :
      (u.app || (u.templates || []).length) ? "Updates are shown at the top of the page." : "Everything is up to date.";
  } catch { info.textContent = "Could not check."; }
}

// ================= JOURNAL =================
async function loadLog() {
  const v = $("view-log");
  if (!$("log")) v.replaceChildren(h("div", { class: "head" }, h("h1", { id: "h-log", text: "Log" }), h("p", { text: "What Local AI Maker did, in plain words. Secrets are never written here." })), h("pre", { id: "log" }));
  try { $("log").textContent = (await api("/api/log")).lines.join("\n"); } catch (e) { banner(e.message); }
}
setInterval(() => { if (!$("view-log").hidden) loadLog(); }, 2000);

// ================= START =================
(async function init() {
  buildCreate();
  try {      // a double-click on a .laim file starts the application with that template
    const launch = await api("/api/template/launch");
    if (launch.error) banner(launch.error.message + (launch.error.action ? " " + launch.error.action : ""));
    else if (launch.open) setSummary(await api("/api/template"));
  } catch { /* nothing given at start */ }
  let st;
  try { st = await api("/api/setup/status"); } catch (e) { return banner(e.message); }
  lockNav(st.mode === "installer" && st.needs_setup);
  show("create");
  loadUpdates();
})();
