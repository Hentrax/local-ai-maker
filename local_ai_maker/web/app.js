const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const native = () => (window.pywebview && window.pywebview.api) || null;

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail || {};
    throw new Error((d.message || res.statusText) + (d.action ? " " + d.action : ""));
  }
  return data;
}

function showError(msg) { $("error").textContent = msg || ""; $("error").hidden = !msg; }

const views = { template: "view-template", settings: "view-settings", log: "view-log" };
function show(name) {
  for (const [k, id] of Object.entries(views)) {
    $(id).hidden = k !== name;
    $("nav-" + k).classList.toggle("active", k === name);
  }
  if (name === "settings") loadSettings();
  if (name === "log") loadLog();
}
for (const k of Object.keys(views)) $("nav-" + k).onclick = () => show(k);

// ---------- template sheet ----------
const stateLabel = { present: ["present", "ok"], absent: ["missing", "warn"], wrong_size: ["wrong size", "bad"], corrupt: ["corrupt", "bad"] };

function renderSheet(s) {
  $("sheet").hidden = false;
  $("s-name").textContent = s.name;
  const m = s.measured;
  $("s-meta").textContent = `Format: ${s.format} · ` + (m ? `median views ${m.median_views} (n=${m.n}, ${m.window || ""} ${m.period || ""})` : "not measured");
  $("s-desc").textContent = s.description || "";
  const hw = s.hardware, r = hw.required;
  let html = `<p class="muted">Required: Nvidia GPU, ${r.vram_gb ?? "?"} GB VRAM, ${r.ram_gb ?? "?"} GB RAM, ~${r.disk_gb ?? "?"} GB disk.</p>`;
  html += hw.problems.length ? hw.problems.map((p) => `<p class="bad">${esc(p)}</p>`).join("") : `<p class="ok">This machine meets the requirements.</p>`;
  html += s.setting_problems.map((p) => `<p class="warn">${esc(p)}</p>`).join("");
  $("s-hw").innerHTML = html;
  $("s-models").querySelector("tbody").innerHTML = s.models.map((m) => {
    const [label, cls] = stateLabel[m.state] || [m.state, ""];
    const lic = m.license_url ? `<a href="${esc(m.license_url)}" target="_blank" rel="noopener">${m.gated ? "accept licence (token needed)" : "licence"}</a>` : "";
    return `<tr><td>${esc(m.role)}</td><td>${esc(m.file)}</td><td>${m.size_gb ?? "?"} GB</td><td class="${cls}">${label}</td><td>${lic}</td></tr>`;
  }).join("");
  $("dl-info").textContent = s.missing_gb ? `${s.missing_gb} GB to download` : "Everything is present";
  $("dl").disabled = !s.missing_gb;
  $("s-stack").querySelector("tbody").innerHTML = s.stack.map((x) =>
    `<tr><td>${esc(x.name)}</td><td>${esc(x.required)}</td><td>${esc(x.installed || "not found")}</td><td class="${x.status === "up to date" ? "ok" : "warn"}">${esc(x.status)}</td></tr>`).join("");
}

async function openTemplate() {
  showError("");
  try { renderSheet(await api("/api/template/open", { path: $("tpl-path").value.trim() })); }
  catch (e) { showError(e.message); }
}
$("tpl-open").onclick = openTemplate;
$("tpl-browse").onclick = async () => { const n = native(); if (n) { const p = await n.pick_file(); if (p) { $("tpl-path").value = p; openTemplate(); } } };

let dlTimer = null;
$("dl").onclick = async () => {
  showError("");
  try { await api("/api/models/download", {}); } catch (e) { return showError(e.message); }
  $("dl-bar").hidden = false;
  clearInterval(dlTimer);
  dlTimer = setInterval(async () => {
    const p = await api("/api/models/progress");
    $("dl-bar").max = p.total || 1; $("dl-bar").value = p.done;
    $("dl-info").textContent = p.state === "running" ? `Downloading ${p.current} (${(p.done / 1e9).toFixed(2)} / ${(p.total / 1e9).toFixed(2)} GB)` : p.state;
    if (p.state !== "running") {
      clearInterval(dlTimer);
      if (p.state === "error") showError(p.error);
      renderSheet(await api("/api/template?verify=true"));
    }
  }, 700);
};

let genTimer = null;
$("gen").onclick = async () => {
  showError("");
  $("gen-result").hidden = true;
  try { await api("/api/generate", {}); } catch (e) { return showError(e.message); }
  $("gen").disabled = true; $("gen-stop").hidden = false; $("gen-bar").hidden = false;
  clearInterval(genTimer);
  genTimer = setInterval(async () => {
    const g = await api("/api/generate/status");
    $("gen-info").textContent = g.message;
    const m = /^Step (\d+) of (\d+)/.exec(g.message || "");
    if (m) { $("gen-bar").max = Number(m[2]); $("gen-bar").value = Number(m[1]) - 1; }
    if (g.state === "running") return;
    clearInterval(genTimer); $("gen").disabled = false; $("gen-stop").hidden = true; $("gen-bar").hidden = true;
    if (g.state === "error") showError(g.message);
    if (g.state === "done") {
      $("gen-info").textContent = "Done.";
      $("gen-result").hidden = false;
      $("gen-result").innerHTML = `<p>Saved in <code>${esc(g.result.dir)}</code></p><p>${g.result.files.map(esc).join(", ")}</p><pre>${esc(g.result.caption)}</pre>`;
    }
  }, 700);
};
$("gen-stop").onclick = async () => { $("gen-stop").disabled = true; await api("/api/generate/stop", {}); setTimeout(() => { $("gen-stop").disabled = false; }, 3000); };

// ---------- settings ----------
const fields = [
  ["comfyui_dir", "ComfyUI folder", "folder"], ["comfyui_python", "ComfyUI Python (python.exe)", "file"],
  ["comfy_models_dir", "ComfyUI models folder", "folder"], ["llama_server", "llama-server.exe", "file"],
  ["gguf_dir", "GGUF models folder", "folder"], ["ffmpeg", "ffmpeg.exe", "file"],
  ["output_dir", "Output folder", "folder"], ["comfy_port", "ComfyUI port (only used to reuse an open instance)", "number"],
  ["reuse_comfy", "Reuse a ComfyUI that is already open on that port", "check"],
  ["hf_token", "Hugging Face token (optional, for gated models; stored in the system keyring)", "password"],
];
async function loadSettings() {
  const s = await api("/api/settings");
  $("settings-form").innerHTML = fields.map(([k, label, kind]) => {
    if (kind === "check") return `<div class="field"><label><input type="checkbox" id="f-${k}" ${s[k] ? "checked" : ""}> ${esc(label)}</label></div>`;
    const val = k === "hf_token" ? "" : esc(s[k]);
    const ph = k === "hf_token" && s.has_hf_token ? "a token is saved (leave empty to keep it)" : "";
    const browse = kind === "file" || kind === "folder" ? `<button data-pick="${k}" data-kind="${kind}">Browse</button>` : "";
    return `<div class="field"><label>${esc(label)}</label><div class="row"><input id="f-${k}" type="${kind === "password" ? "password" : kind === "number" ? "number" : "text"}" value="${val}" placeholder="${ph}">${browse}</div></div>`;
  }).join("");
  document.querySelectorAll("[data-pick]").forEach((b) => b.onclick = async () => {
    const n = native(); if (!n) return;
    const p = b.dataset.kind === "folder" ? await n.pick_folder() : await n.pick_exe();
    if (p) $("f-" + b.dataset.pick).value = p;
  });
}
$("settings-save").onclick = async () => {
  const body = {};
  for (const [k, , kind] of fields) {
    const el = $("f-" + k);
    if (kind === "check") body[k] = el.checked;
    else if (kind === "number") body[k] = Number(el.value) || 8188;
    else if (k === "hf_token") { if (el.value) body[k] = el.value; }
    else body[k] = el.value.trim();
  }
  try { const r = await api("/api/settings", body); $("settings-info").textContent = r.problems.length ? r.problems.join(" ") : "Saved."; loadSettings(); }
  catch (e) { showError(e.message); }
};

// ---------- log ----------
async function loadLog() { $("log").textContent = (await api("/api/log")).lines.join("\n"); }
setInterval(() => { if (!$("view-log").hidden) loadLog(); }, 2000);
