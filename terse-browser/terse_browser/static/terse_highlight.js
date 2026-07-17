/**
 * TERSE highlighter aligned with the TextMate grammar in
 * terse-extra/vscode-plugin/syntaxes/terse.tmLanguage.json
 * (scopes → CSS classes; colors match the extension defaults).
 *
 * Not a full Oniguruma/TM engine — line-oriented coverage of the
 * constructs agents actually emit. Escapes HTML; preserves nowrap
 * when rendered inside <pre class="pre">.
 */

const esc = (s) =>
  String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");

const span = (cls, text) =>
  text === "" ? "" : `<span class="tm ${cls}">${esc(text)}</span>`;

/** Directive keywords (active + mutation) from the grammar. */
const DIR_RE =
  /\b(WHERE|REFERENCES|CONTAINERS|WHEN|DEPTH|CONTAINS|HAS|WAS|REMOVED|MOVED|NEW|FILL|AS|APPEND|MERGED|FIRST|LAST|BEFORE|AFTER)\b/g;
const RESERVED_RE =
  /\b(FUZZY|LINQ|AUTONUMBER|MORE|ALL_OBJECTS|ALL_CONTAINERS|SOURCE)\b/g;

function paintDirectives(chunk) {
  // reserved first (illegal), then directive keywords
  let html = "";
  let i = 0;
  const re = new RegExp(
    `${RESERVED_RE.source}|${DIR_RE.source}`,
    "g",
  );
  let m;
  const s = chunk;
  while ((m = re.exec(s)) !== null) {
    if (m.index > i) html += esc(s.slice(i, m.index));
    const word = m[0];
    const cls = RESERVED_RE.test(word)
      ? "reserved"
      : "directive";
    RESERVED_RE.lastIndex = 0;
    html += span(cls, word);
    i = m.index + word.length;
  }
  if (i < s.length) html += esc(s.slice(i));
  return html;
}

function paintReference(rest) {
  // @path.with.dots until ; ) " // or EOL
  if (!rest.startsWith("@")) return null;
  let j = 1;
  while (j < rest.length) {
    const c = rest[j];
    if (c === ";" || c === ")" || c === '"' || c === "\n") break;
    if (c === "/" && rest[j + 1] === "/") break;
    j++;
  }
  const body = rest.slice(0, j);
  let html = span("ref-at", "@");
  let k = 1;
  while (k < body.length) {
    const dot = body.indexOf(".", k);
    if (dot < 0) {
      html += span("ref", body.slice(k));
      break;
    }
    if (dot > k) html += span("ref", body.slice(k, dot));
    html += span("dot", ".");
    k = dot + 1;
  }
  return { html, len: j };
}

function paintString(rest) {
  if (!rest.startsWith('"') || rest.startsWith('"""')) return null;
  let j = 1;
  let html = span("str-punct", '"');
  while (j < rest.length) {
    if (rest[j] === "\\" && j + 1 < rest.length) {
      html += span("escape", rest.slice(j, j + 2));
      j += 2;
      continue;
    }
    if (rest[j] === '"') {
      html += span("str-punct", '"');
      j++;
      break;
    }
    // gather run of plain chars
    let k = j;
    while (k < rest.length && rest[k] !== "\\" && rest[k] !== '"') k++;
    html += span("string", rest.slice(j, k));
    j = k;
  }
  return { html: `<span class="tm string-wrap">${html}</span>`, len: j };
}

function paintAttrList(src, start) {
  // start at '('
  if (src[start] !== "(") return null;
  let html = span("paren", "(");
  let i = start + 1;
  let itemStart = true;

  while (i < src.length) {
    if (src[i] === ")") {
      html += span("paren", ")");
      i++;
      break;
    }
    if (src[i] === ";") {
      html += span("semi", ";");
      i++;
      itemStart = true;
      continue;
    }
    if (src[i] === " " || src[i] === "\t") {
      html += esc(src[i]);
      i++;
      continue;
    }
    if (itemStart && (src[i] === "+" || src[i] === "-")) {
      html += span("mod", src[i]);
      i++;
      itemStart = false;
      continue;
    }
    if (src[i] === "[") {
      const close = src.indexOf("]", i);
      const end = close < 0 ? src.length : close + 1;
      html += span("bracketed", src.slice(i, end));
      i = end;
      itemStart = false;
      continue;
    }
    if (src[i] === '"') {
      const r = paintString(src.slice(i));
      if (r) {
        html += r.html;
        i += r.len;
        itemStart = false;
        continue;
      }
    }
    if (src[i] === "@") {
      const r = paintReference(src.slice(i));
      if (r) {
        html += r.html;
        i += r.len;
        itemStart = false;
        continue;
      }
    }

    // identifier: value  or  flag
    // look for `: ` (colon-space) within this attribute slot
    let j = i;
    while (j < src.length && src[j] !== ";" && src[j] !== ")") j++;
    const slot = src.slice(i, j);
    const colon = slot.search(/:[ \t]/);
    if (colon >= 0) {
      const key = slot.slice(0, colon);
      const sep = slot.slice(colon).match(/^:[ \t]+/)[0];
      const val = slot.slice(colon + sep.length);
      html += span("key", key) + span("colon", sep);
      html += paintValue(val);
    } else {
      html += span("flag", slot);
    }
    i = j;
    itemStart = false;
  }
  return { html, len: i - start };
}

function paintValue(val) {
  const t = val.trimStart();
  const lead = val.slice(0, val.length - t.length);
  let html = esc(lead);
  if (!t) return html;

  if (t.startsWith('"')) {
    const r = paintString(t);
    if (r) return html + r.html + esc(t.slice(r.len));
  }
  if (t.startsWith("@")) {
    const r = paintReference(t);
    if (r) return html + r.html + esc(t.slice(r.len));
  }
  if (/^(true|false)\b/.test(t)) {
    const m = t.match(/^(true|false)/)[0];
    return html + span("bool", m) + esc(t.slice(m.length));
  }
  if (/^\d{1,2}\/\d{1,2}\/\d{4}\b/.test(t) || /^\d{4}-\d{2}-\d{2}/.test(t)) {
    const m = t.match(/^[\d\-/:T]+/)[0];
    return html + span("date", m) + esc(t.slice(m.length));
  }
  if (/^[+-]?\d+(\.\d+)?\b/.test(t)) {
    const m = t.match(/^[+-]?\d+(\.\d+)?/)[0];
    return html + span("number", m) + esc(t.slice(m.length));
  }
  return html + span("value", t);
}

function paintTailAndRest(rest) {
  // rest may include names, dots, @refs, (attrs), [directive tail], // comment
  let html = "";
  let i = 0;
  while (i < rest.length) {
    if (rest.startsWith("//", i)) {
      html += span("comment", rest.slice(i));
      break;
    }
    if (rest[i] === "(") {
      const r = paintAttrList(rest, i);
      if (r) {
        html += r.html;
        i += r.len;
        continue;
      }
    }
    if (rest[i] === "[") {
      const close = rest.indexOf("]", i);
      const end = close < 0 ? rest.length : close + 1;
      const inner = rest.slice(i, end);
      html +=
        span("tail-brack", inner[0]) +
        paintDirectives(inner.slice(1, close < 0 ? undefined : -1)) +
        (close >= 0 ? span("tail-brack", "]") : "");
      i = end;
      continue;
    }
    if (rest[i] === "@") {
      const r = paintReference(rest.slice(i));
      if (r) {
        html += r.html;
        i += r.len;
        continue;
      }
    }
    if (rest[i] === ".") {
      html += span("dot", ".");
      i++;
      continue;
    }
    if (rest[i] === "*") {
      html += span("wild", "*");
      i++;
      continue;
    }
    if (rest[i] === '"') {
      const r = paintString(rest.slice(i));
      if (r) {
        html += r.html;
        i += r.len;
        continue;
      }
    }

    // name run until special
    let j = i;
    while (
      j < rest.length &&
      !'(.@["*/'.includes(rest[j]) &&
      !(rest[j] === "/" && rest[j + 1] === "/")
    ) {
      j++;
    }
    if (j > i) {
      const chunk = rest.slice(i, j);
      // may contain directive keywords (WAS Old, etc.)
      html += paintDirectives(chunk);
      i = j;
      continue;
    }
    html += esc(rest[i]);
    i++;
  }
  return html;
}

function highlightLine(line, nameClass) {
  // leading ws
  const m = line.match(/^(\s*)(.*)$/);
  const lead = m[1];
  const body = m[2];
  if (!body) return esc(line);

  if (body.startsWith("//")) {
    return esc(lead) + span("comment", body);
  }

  // text sugar: "..."
  if (body.startsWith('"') && !body.startsWith('"""')) {
    const r = paintString(body);
    if (r) {
      return (
        esc(lead) +
        r.html +
        (r.len < body.length ? paintTailAndRest(body.slice(r.len)) : "")
      );
    }
  }

  // container
  const cont = body.match(/^(#+)([ \t]+)(.*)$/) || body.match(/^(#+)()(.*)$/);
  if (cont && cont[1]) {
    const [, hashes, sp, rest] = cont;
    // name until special
    let ni = 0;
    while (
      ni < rest.length &&
      !'(.@["'.includes(rest[ni]) &&
      !(rest[ni] === "/" && rest[ni + 1] === "/")
    ) {
      // stop before CAPS directive as separate? keep in name paintDirectives
      ni++;
    }
    // Better: find first ( [ @ " // or end; path dots stay in name region
    ni = 0;
    while (ni < rest.length) {
      if ("([@\"".includes(rest[ni])) break;
      if (rest[ni] === "/" && rest[ni + 1] === "/") break;
      ni++;
    }
    const namePart = rest.slice(0, ni);
    const after = rest.slice(ni);
    // paint path dots inside name
    let nameHtml = "";
    let p = 0;
    while (p < namePart.length) {
      const d = namePart.indexOf(".", p);
      if (d < 0) {
        nameHtml += span("name-container", namePart.slice(p));
        break;
      }
      if (d > p) nameHtml += span("name-container", namePart.slice(p, d));
      nameHtml += span("dot", ".");
      p = d + 1;
    }
    return (
      esc(lead) +
      span("depth", hashes) +
      esc(sp) +
      nameHtml +
      paintTailAndRest(after)
    );
  }

  // query
  if (body.startsWith("?")) {
    return esc(lead) + span("query", "?") + paintTailAndRest(body.slice(1));
  }

  // object (optional leading - removal)
  let rest = body;
  let prefix = "";
  if (rest.startsWith("-") && rest.length > 1 && !rest.startsWith("--")) {
    // removal prefix only when followed by name-ish
    prefix = span("removal", "-");
    rest = rest.slice(1);
  }
  let ni = 0;
  while (ni < rest.length) {
    if ("([@\"".includes(rest[ni])) break;
    if (rest[ni] === "/" && rest[ni + 1] === "/") break;
    ni++;
  }
  const namePart = rest.slice(0, ni);
  const after = rest.slice(ni);
  let nameHtml = "";
  let p = 0;
  while (p < namePart.length) {
    const d = namePart.indexOf(".", p);
    if (d < 0) {
      nameHtml += span(nameClass || "name-object", namePart.slice(p));
      break;
    }
    if (d > p) nameHtml += span(nameClass || "name-object", namePart.slice(p, d));
    nameHtml += span("dot", ".");
    p = d + 1;
  }
  return esc(lead) + prefix + nameHtml + paintTailAndRest(after);
}

/**
 * @param {string} source
 * @returns {string} HTML (safe)
 */
export function highlightTerse(source) {
  if (source == null || source === "") return "";
  const lines = String(source).split("\n");
  let inTriple = false;
  const out = [];

  for (const line of lines) {
    if (inTriple) {
      if (/^\s*"""\s*$/.test(line)) {
        const m = line.match(/^(\s*)(""")(\s*)$/);
        out.push(
          esc(m[1]) + span("str-punct", '"""') + esc(m[3]),
        );
        inTriple = false;
      } else {
        out.push(span("string-triple", line));
      }
      continue;
    }
    if (/^\s*"""\s*$/.test(line)) {
      const m = line.match(/^(\s*)(""")(\s*)$/);
      out.push(esc(m[1]) + span("str-punct", '"""') + esc(m[3]));
      inTriple = true;
      continue;
    }
    out.push(highlightLine(line, "name-object"));
  }
  return out.join("\n");
}

export function escapeHtml(source) {
  return esc(source ?? "");
}
