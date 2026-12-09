/**
 * Lightweight XSS-safe Markdown renderer for DARBAR chat messages.
 * Escapes all raw HTML first, then converts headings (#), dividers (---),
 * nested/ordered lists (* / - / 1.), bold (**), italic (*), and inline code (`).
 */
const escapeHTML = value =>
  String(value ?? "").replace(/[&<>"']/g, ch => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;"
  })[ch]);

function formatInline(raw) {
  let out = escapeHTML(raw);
  const codes = [];
  out = out.replace(/`([^`\n]+)`/g, (_, inner) => {
    const idx = codes.push(`<code class="md-code">${inner}</code>`) - 1;
    return `\u0000CODE${idx}\u0000`;
  });

  out = out
    .replace(/\*\*([^\n*]+?)\*\*/g, "<strong>$1</strong>")
    .replace(/__([^\n_]+?)__/g, "<strong>$1</strong>")
    .replace(/(^|[^\*])\*([^\n*]+?)\*(?!\*)/g, "$1<em>$2</em>");

  return out.replace(/\u0000CODE(\d+)\u0000/g, (_, i) => codes[Number(i)] || "");
}

const CARET_HTML = '<span class="streaming-caret" aria-hidden="true"></span>';

export function renderSafeMarkdown(rawText, streaming = false) {
  const lines = String(rawText ?? "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let para = [];
  let inUl = false;
  let inSubUl = false;
  let inOl = false;

  const flushPara = () => {
    if (!para.length) return;
    out.push(`<p class="md-p">${para.map(formatInline).join("<br />")}</p>`);
    para = [];
  };

  const closeSubUl = () => {
    if (inSubUl) {
      out.push("</ul></li>");
      inSubUl = false;
    }
  };

  const closeLists = () => {
    if (inSubUl) {
      out.push("</ul></li>");
      inSubUl = false;
    } else if (inUl && out.length && out[out.length - 1].startsWith("<li class=\"md-li\">") && !out[out.length - 1].endsWith("</li>")) {
      out[out.length - 1] += "</li>";
    }
    if (inUl) {
      out.push("</ul>");
      inUl = false;
    }
    if (inOl) {
      out.push("</ol>");
      inOl = false;
    }
  };

  for (const line of lines) {
    if (!line.trim()) {
      flushPara();
      closeLists();
      continue;
    }

    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      flushPara();
      closeLists();
      out.push('<hr class="md-hr" />');
      continue;
    }

    const heading = line.match(/^\s*(#{1,4})\s+(.+?)\s*$/);
    if (heading) {
      flushPara();
      closeLists();
      const tag = heading[1].length >= 4 ? "h4" : "h3";
      out.push(`<${tag} class="md-h">${formatInline(heading[2])}</${tag}>`);
      continue;
    }

    const bullet = line.match(/^(\s*)[*+-]\s+(.+)$/);
    if (bullet) {
      flushPara();
      if (inOl) {
        out.push("</ol>");
        inOl = false;
      }
      const isNested = bullet[1].length >= 2 && inUl;
      if (isNested) {
        if (!inSubUl) {
          if (out.length && out[out.length - 1].endsWith("</li>")) {
            out[out.length - 1] = out[out.length - 1].slice(0, -5);
          } else if (!inUl) {
            out.push('<ul class="md-ul">');
            inUl = true;
          }
          out.push('<ul class="md-ul">');
          inSubUl = true;
        }
        out.push(`<li class="md-li">${formatInline(bullet[2])}</li>`);
      } else {
        closeSubUl();
        if (!inUl) {
          out.push('<ul class="md-ul">');
          inUl = true;
        }
        out.push(`<li class="md-li">${formatInline(bullet[2])}</li>`);
      }
      continue;
    }

    const ordered = line.match(/^\s*\d+[.)]\s+(.+)$/);
    if (ordered) {
      flushPara();
      if (inUl) closeLists();
      if (!inOl) {
        out.push('<ol class="md-ol">');
        inOl = true;
      }
      out.push(`<li class="md-li">${formatInline(ordered[1])}</li>`);
      continue;
    }

    closeLists();
    para.push(line);
  }

  flushPara();
  closeLists();

  if (!out.length) {
    return streaming ? CARET_HTML : "";
  }

  if (streaming) {
    for (let i = out.length - 1; i >= 0; i--) {
      const m = out[i].match(/^(.*)(<\/(?:p|li|h3|h4)>)$/);
      if (m) {
        out[i] = m[1] + CARET_HTML + m[2];
        break;
      }
      if (i === 0) out.push(CARET_HTML);
    }
  }

  return `<div class="md-body">${out.join("")}</div>`;
}
