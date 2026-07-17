import { highlightTerse } from "../terse_browser/static/terse_highlight.js";

const s = [
  "# Chars",
  '## Kell(level: 5; class: fighter; wounded)',
  "### Inventory(almost full)",
  "steel sword(good condition; damage: +1)",
  "// note",
  '? Chars.* [WHERE Its.hp > 10; CONTAINS "sword"]',
  "@Places.Resort",
  '"sugar text"',
  '"""',
  "block",
  '"""',
].join("\n");

const h = highlightTerse(s);
const checks = {
  depth: h.includes("tm depth"),
  key: h.includes("tm key"),
  query: h.includes("tm query"),
  comment: h.includes("tm comment"),
  string: h.includes("tm string") || h.includes("string-triple"),
  directive: h.includes("tm directive"),
};
console.log(checks);
if (!Object.values(checks).every(Boolean)) {
  console.error(h);
  process.exit(1);
}
console.log("ok");
