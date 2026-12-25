// Small, safe Markdown for AI answers: parsed into plain data and drawn by Markdown.svelte as text
// nodes only (no innerHTML). Supports headings, lists, tables, code blocks, `code` and **bold**.
import { cleanAi } from "./incidents.js";

const MD_SPECIAL = /^\s*(```|#{1,4}\s|[-*•]\s+|\d+[.)]\s+)/;
const isSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(l || "");
const cells = (l) => l.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());

/** "a `b` **c**" → [{t:"text",v:"a "},{t:"code",v:"b"},{t:"text",v:" "},{t:"bold",v:"c"}] */
export function inline(text) {
  const out = [];
  const re = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push({ t: "text", v: text.slice(last, m.index) });
    const tok = m[0];
    out.push(tok[0] === "`" ? { t: "code", v: tok.slice(1, -1) } : { t: "bold", v: tok.slice(2, -2) });
    last = m.index + tok.length;
  }
  if (last < text.length) out.push({ t: "text", v: text.slice(last) });
  return out;
}

export function parse(text) {
  const lines = cleanAi(String(text || "").replace(/\r/g, "")).split("\n");
  const blocks = [];
  const isTable = (k) => lines[k].includes("|") && k + 1 < lines.length && isSep(lines[k + 1]);
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^\s*```/.test(l)) {
      const buf = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
      i++;
      blocks.push({ t: "pre", code: buf.join("\n") });
      continue;
    }
    const h = l.match(/^\s*(#{1,4})\s+(.*)$/);
    if (h) { blocks.push({ t: "h", level: h[1].length, parts: inline(h[2]) }); i++; continue; }
    if (isTable(i)) {
      const head = cells(l).map(inline);
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(cells(lines[i++]).map(inline));
      blocks.push({ t: "table", head, rows });
      continue;
    }
    if (/^\s*[-*•]\s+/.test(l) || /^\s*\d+[.)]\s+/.test(l)) {
      const ordered = /^\s*\d+[.)]\s+/.test(l);
      const re = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*•]\s+/;
      const items = [];
      while (i < lines.length && re.test(lines[i])) items.push(inline(lines[i++].replace(re, "")));
      blocks.push({ t: "list", ordered, items });
      continue;
    }
    if (!l.trim()) { i++; continue; }
    const plines = [];
    while (i < lines.length && lines[i].trim() && !MD_SPECIAL.test(lines[i]) && !isTable(i)) plines.push(inline(lines[i++]));
    blocks.push({ t: "p", lines: plines });
  }
  return blocks;
}
