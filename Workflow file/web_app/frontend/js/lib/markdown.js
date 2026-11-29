// A small, safe Markdown renderer for the assistant's answers.
// It builds DOM nodes directly (never innerHTML), so model output cannot inject markup or scripts.
// Supported: paragraphs, bullet and numbered lists, **bold**, *italic*, `code`, and [n] source citations.

import { h } from "./dom.js";

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*|\[\d+(?:\s*,\s*\d+)*\])/g;

function inline(text, onCite) {
  return text.split(INLINE).filter(Boolean).map((part) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) return h("strong", null, part.slice(2, -2));
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) return h("code", null, part.slice(1, -1));
    if (/^\*[^*]+\*$/.test(part)) return h("em", null, part.slice(1, -1));
    if (/^\[\d+(?:\s*,\s*\d+)*\]$/.test(part)) {
      return part.slice(1, -1).split(",").map((n) => h("button", { class: "cite", type: "button", title: `Show source ${n.trim()}`, "aria-label": `Source ${n.trim()}`, onclick: () => onCite?.(Number(n)) }, n.trim()));
    }
    return part;
  });
}

export function renderMarkdown(text, onCite) {
  const out = [];
  let list = null, paragraph = [];
  const flush = () => { if (paragraph.length) { out.push(h("p", null, inline(paragraph.join(" "), onCite))); paragraph = []; } };
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/), numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (bullet || numbered) {
      flush();
      const tag = bullet ? "ul" : "ol";
      if (!list || list.tagName.toLowerCase() !== tag) { list = h(tag); out.push(list); }
      list.append(h("li", null, inline((bullet || numbered)[1], onCite)));
    } else if (!line.trim()) {
      flush(); list = null;
    } else {
      list = null;
      paragraph.push(line.replace(/^#{1,6}\s+/, "").trim());
    }
  }
  flush();
  return out;
}
