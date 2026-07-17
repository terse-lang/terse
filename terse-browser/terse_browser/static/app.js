/**
 * TERSE Browser client — mirrors MCP:
 *   terse_command(declarations, queries, namespace)
 *   terse_info(namespace?)
 * Side-by-side inputs → one call. Info returns TERSE (not JSON).
 */

import { highlightTerse, escapeHtml } from "./terse_highlight.js";

const $ = (id) => document.getElementById(id);

const nsEl = $("namespace");
const statusEl = $("store-status");
const logEl = $("log");
const declEl = $("declarations");
const queriesEl = $("queries");
const btnSend = $("btn-send");
const btnCheck = $("btn-check");
const btnInfo = $("btn-info");
const toggleHl = $("toggle-hl");

const LS_NS = "terse-browser.namespace";
const LS_HL = "terse-browser.highlight";

let highlightOn = localStorage.getItem(LS_HL) !== "0";

if (toggleHl) {
  toggleHl.checked = highlightOn;
  toggleHl.addEventListener("change", () => {
    highlightOn = toggleHl.checked;
    localStorage.setItem(LS_HL, highlightOn ? "1" : "0");
    rehighlightLog();
  });
}

function renderTerse(text) {
  if (text == null || text === "") return "";
  return highlightOn ? highlightTerse(text) : escapeHtml(text);
}

function renderPlain(text) {
  return escapeHtml(text ?? "");
}

const savedNs = localStorage.getItem(LS_NS);
if (savedNs) nsEl.value = savedNs;
if (!nsEl.value.trim()) nsEl.value = "default";

nsEl.addEventListener("change", () => {
  localStorage.setItem(LS_NS, namespace());
});

function namespace() {
  const v = nsEl.value.trim();
  return v || "default";
}

function setStatus(text, kind) {
  statusEl.textContent = text;
  statusEl.classList.remove("ok", "bad");
  if (kind) statusEl.classList.add(kind);
  statusEl.title = text;
}

function channelBlock(kind, label, text, asTerse) {
  if (text == null || text === "") return "";
  const body = asTerse ? renderTerse(text) : renderPlain(text);
  return `
    <div class="channel ${kind}">
      <div class="bubble-label">${escapeHtml(label)}</div>
      <pre class="pre" data-raw="${encodeURIComponent(text)}" data-terse="${asTerse ? "1" : "0"}">${body}</pre>
    </div>`;
}

function appendEntry({ role, op, declarations, queries, body, result, detail, ns }) {
  const entry = document.createElement("article");
  entry.className = "entry";

  if (role === "user") {
    if (op === "terse_command") {
      const bits = [
        channelBlock("user-decl", "declarations", declarations || "", true),
        channelBlock("user-q", "queries", queries || "", true),
      ].join("");
      entry.innerHTML = `
        <div class="entry-meta">
          <span class="pill command">terse_command</span>
          <span class="pill phase">ns ${escapeHtml(ns || "default")}</span>
          <span>you</span>
        </div>
        <div class="bubble user dual">
          ${bits}
        </div>`;
    } else {
      entry.innerHTML = `
        <div class="entry-meta">
          <span class="pill ${escapeHtml(op)}">${escapeHtml(op)}</span>
          ${ns ? `<span class="pill phase">ns ${escapeHtml(ns)}</span>` : ""}
          <span>you</span>
        </div>
        <div class="bubble user">
          <pre class="pre" data-raw="${encodeURIComponent(body || "")}" data-terse="0">${
            renderPlain(body || "")
          }</pre>
        </div>`;
    }
  } else if (role === "result" && result) {
    const rcClass = result.is_error ? "rc-err" : "rc-ok";
    const asTerseOut = true; // output is always TERSE (command queries or info)
    const bits = [
      channelBlock("output", "output", result.output, asTerseOut),
      channelBlock("errors", "errors", result.errors, false),
      channelBlock("system", "system", result.system, false),
    ].join("");
    const empty =
      !result.output && !result.errors && !result.system
        ? `<div class="channel output"><div class="bubble-label">output</div><pre class="pre">(empty — commands never return results; add a queries channel to read)</pre></div>`
        : "";
    const phaseHint =
      result.declarations || result.queries
        ? `<span class="pill phase">${[
            result.declarations ? "decl" : null,
            result.queries ? "query" : null,
          ]
            .filter(Boolean)
            .join("+")}</span>`
        : "";
    const nsHint = result.namespace
      ? `<span class="pill phase">ns ${escapeHtml(result.namespace)}</span>`
      : "";
    entry.innerHTML = `
      <div class="entry-meta">
        <span class="pill ${escapeHtml(result.op || op)}">${escapeHtml(result.op || op)}</span>
        <span class="pill ${rcClass}">rc ${escapeHtml(String(result.returncode))}</span>
        ${phaseHint}
        ${nsHint}
        ${result.is_error ? `<span class="pill rc-err">isError</span>` : ""}
      </div>
      <div class="bubble">
        ${bits || empty}
      </div>`;
  } else if (role === "note") {
    entry.innerHTML = `
      <div class="entry-meta"><span class="pill">note</span></div>
      <div class="bubble"><pre class="pre">${renderPlain(detail || "")}</pre></div>`;
  }

  logEl.appendChild(entry);
  entry.scrollIntoView({ block: "end", behavior: "smooth" });
}

function rehighlightLog() {
  logEl.querySelectorAll("pre.pre[data-raw]").forEach((pre) => {
    const raw = decodeURIComponent(pre.dataset.raw || "");
    const asTerse = pre.dataset.terse === "1";
    pre.innerHTML = asTerse ? renderTerse(raw) : renderPlain(raw);
  });
}

async function post(path, payload) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload ?? {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data.detail || res.statusText || "request failed";
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

async function checkNamespace() {
  const ns = namespace();
  try {
    const r = await post("/api/namespace/check", { namespace: ns });
    localStorage.setItem(LS_NS, r.namespace);
    nsEl.value = r.namespace;
    if (r.exists) {
      const size = r.size_bytes != null ? `${r.size_bytes} B` : "ok";
      const map = r.mapped ? " · mapped" : "";
      setStatus(`${r.namespace} · ${size}${map}`, "ok");
    } else {
      setStatus(`${r.namespace} · absent`, "bad");
    }
    // Operator hover: resolved path (not shown as primary UI)
    if (r.path) statusEl.title = r.path;
    return r;
  } catch (e) {
    setStatus(e.message || "invalid", "bad");
    return null;
  }
}

async function sendInfo(ev) {
  const ns = namespace();
  // Info can inventory all namespaces (omit) or filter to current.
  // Default UX: filter to the selected namespace (matches focusing that store).
  // Shift+Info → full inventory.
  const full = Boolean(ev && ev.shiftKey);
  appendEntry({
    role: "user",
    op: "info",
    body: full ? "(terse_info — all namespaces)" : `(terse_info ns=${ns})`,
    ns: full ? null : ns,
  });
  btnInfo.disabled = true;
  try {
    const result = await post(
      "/api/info",
      full ? {} : { namespace: ns },
    );
    appendEntry({ role: "result", op: "info", result });
  } catch (e) {
    appendEntry({ role: "note", detail: String(e.message || e) });
  } finally {
    btnInfo.disabled = false;
  }
}

function channelHasContent(text) {
  return Boolean(text && text.trim());
}

function queriesHasContent(text) {
  if (!text) return false;
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    if (/^\s*\/\//.test(line)) continue;
    return true;
  }
  return false;
}

async function sendCommand() {
  const ns = namespace();
  const declarations = declEl.value;
  const queries = queriesEl.value;
  const hasDecl = channelHasContent(declarations);
  const hasQ = queriesHasContent(queries);

  if (!hasDecl && !hasQ) {
    appendEntry({
      role: "note",
      detail:
        "at least one channel required: declarations (mutations), queries (reads), or both.",
    });
    return;
  }

  const check = await checkNamespace();
  if (!check) return;
  // queries-only against absent ns will 400 from API; still try so error is logged
  if (!check.exists && !hasDecl) {
    appendEntry({
      role: "note",
      detail: `namespace '${ns}' does not exist (reads never auto-create). Use terse-mcp init --namespace ${ns}`,
    });
    return;
  }

  appendEntry({
    role: "user",
    op: "terse_command",
    declarations: hasDecl ? declarations : "",
    queries: hasQ ? queries : "",
    ns,
  });
  btnSend.disabled = true;
  try {
    const result = await post("/api/command", {
      namespace: ns,
      declarations: hasDecl ? declarations : null,
      queries: hasQ ? queries : null,
    });
    appendEntry({ role: "result", op: "terse_command", result });
    await checkNamespace();
  } catch (e) {
    appendEntry({ role: "note", detail: String(e.message || e) });
  } finally {
    btnSend.disabled = false;
    (hasDecl ? declEl : queriesEl).focus();
  }
}

function bindEnter(el) {
  el.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendCommand();
    }
  });
}

btnCheck.addEventListener("click", () => checkNamespace());
btnInfo.addEventListener("click", (e) => sendInfo(e));
btnSend.addEventListener("click", () => sendCommand());
bindEnter(declEl);
bindEnter(queriesEl);

checkNamespace().catch(() => {});
