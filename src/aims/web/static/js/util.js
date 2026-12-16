/**
 * Shared DOM, formatting, and safe Markdown rendering utilities for AIMS.
 */

const SAFE_URL_PROTOCOLS = new Set(["http:", "https:"]);

/**
 * Create a DOM element with attributes and children. Never uses innerHTML.
 * @param {string} tag
 * @param {Record<string, any> | null} [attrs]
 * @param {...any} children
 * @returns {HTMLElement}
 */
export function el(tag, attrs = null, ...children) {
  const node = document.createElement(tag);

  if (attrs && typeof attrs === "object") {
    for (const [key, val] of Object.entries(attrs)) {
      if (val === null || val === undefined || val === false) {
        continue;
      }
      if (key === "class" || key === "className") {
        node.className = String(val);
      } else if (key === "style") {
        if (typeof val === "string") {
          node.style.cssText = val;
        } else if (typeof val === "object") {
          for (const [prop, sVal] of Object.entries(val)) {
            if (sVal !== null && sVal !== undefined) {
              if (prop.startsWith("--")) {
                node.style.setProperty(prop, String(sVal));
              } else {
                node.style[prop] = String(sVal);
              }
            }
          }
        }
      } else if (key === "dataset" && typeof val === "object") {
        for (const [dKey, dVal] of Object.entries(val)) {
          if (dVal !== null && dVal !== undefined) {
            node.dataset[dKey] = String(dVal);
          }
        }
      } else if (key.startsWith("on") && typeof val === "function") {
        const eventName = key.slice(2).toLowerCase();
        node.addEventListener(eventName, val);
      } else if (
        key === "checked" ||
        key === "disabled" ||
        key === "selected" ||
        key === "hidden" ||
        key === "readOnly" ||
        key === "required" ||
        key === "open"
      ) {
        node[key] = Boolean(val);
        if (val === true && key !== "checked" && key !== "selected") {
          node.setAttribute(key.toLowerCase(), "");
        }
      } else if (key === "value") {
        node.value = String(val);
      } else if (val === true) {
        node.setAttribute(key, "");
      } else {
        node.setAttribute(key, String(val));
      }
    }
  }

  appendChildren(node, children);
  return node;
}

function appendChildren(parent, items) {
  for (const child of items) {
    if (child === null || child === undefined || child === false) {
      continue;
    }
    if (Array.isArray(child)) {
      appendChildren(parent, child);
    } else if (child instanceof Node) {
      parent.appendChild(child);
    } else {
      parent.appendChild(document.createTextNode(String(child)));
    }
  }
}

/**
 * Format an ISO-8601 timestamp into a concise human-readable date.
 * @param {string | Date | null | undefined} iso
 * @returns {string}
 */
export function fmtDate(iso) {
  if (!iso) {
    return "";
  }
  const date = iso instanceof Date ? iso : new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return String(iso);
  }
  return date.toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

const numberFormatter = new Intl.NumberFormat();

/**
 * Format a numeric value with locale grouping.
 * @param {number | string | null | undefined} n
 * @returns {string}
 */
export function fmtNumber(n) {
  if (n === null || n === undefined || n === "") {
    return "0";
  }
  const num = Number(n);
  if (!Number.isFinite(num)) {
    return String(n);
  }
  return numberFormatter.format(num);
}

/**
 * Escape special HTML characters in a plain text string.
 * @param {unknown} s
 * @returns {string}
 */
export function escapeText(s) {
  if (s === null || s === undefined) {
    return "";
  }
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHttpUrl(raw) {
  if (typeof raw !== "string") {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (SAFE_URL_PROTOCOLS.has(parsed.protocol)) {
      return parsed.href;
    }
  } catch (_e) {
    return null;
  }
  return null;
}

/**
 * Parse inline markdown (code, links, bold, italic) into DOM nodes.
 * @param {string} text
 * @returns {DocumentFragment}
 */
function renderInline(text) {
  const frag = document.createDocumentFragment();
  if (!text) {
    return frag;
  }

  // Matches: `code`, [label](url), **bold**, __bold__, *italic*, _italic_
  const tokenRe = /(`[^`]+`|\[([^\]]+)\]\(([^)\s]+)\)|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*\n]+)\*|_([^_\n]+)_)/g;
  let lastIndex = 0;
  let match;

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      frag.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }

    const full = match[0];
    if (full.startsWith("`")) {
      const code = document.createElement("code");
      code.textContent = full.slice(1, -1);
      frag.appendChild(code);
    } else if (match[2] !== undefined && match[3] !== undefined) {
      const href = safeHttpUrl(match[3]);
      if (href) {
        const a = document.createElement("a");
        a.href = href;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = match[2];
        frag.appendChild(a);
      } else {
        frag.appendChild(document.createTextNode(match[2]));
      }
    } else if (match[4] !== undefined || match[5] !== undefined) {
      const strong = document.createElement("strong");
      strong.appendChild(renderInline(match[4] ?? match[5]));
      frag.appendChild(strong);
    } else if (match[6] !== undefined || match[7] !== undefined) {
      const em = document.createElement("em");
      em.appendChild(renderInline(match[6] ?? match[7]));
      frag.appendChild(em);
    } else {
      frag.appendChild(document.createTextNode(full));
    }

    lastIndex = tokenRe.lastIndex;
  }

  if (lastIndex < text.length) {
    frag.appendChild(document.createTextNode(text.slice(lastIndex)));
  }

  return frag;
}

/**
 * Render a safe Markdown subset into a DocumentFragment using DOM APIs only.
 * Supports headings (# to ####), paragraphs, unordered/ordered/nested lists,
 * blockquotes, horizontal rules, bold, italic, inline code, and http/https links.
 * Never uses innerHTML.
 * @param {string} mdString
 * @returns {DocumentFragment}
 */
export function renderMarkdown(mdString) {
  const frag = document.createDocumentFragment();
  if (!mdString || typeof mdString !== "string") {
    return frag;
  }

  const lines = mdString.replace(/\r\n?/g, "\n").split("\n");
  let paragraphLines = [];
  let blockquoteLines = [];
  /** @type {Array<{ el: HTMLElement, type: "ul" | "ol", indent: number }>} */
  let listStack = [];

  const flushParagraph = () => {
    if (paragraphLines.length === 0) {
      return;
    }
    const p = document.createElement("p");
    p.appendChild(renderInline(paragraphLines.join(" ").trim()));
    frag.appendChild(p);
    paragraphLines = [];
  };

  const flushBlockquote = () => {
    if (blockquoteLines.length === 0) {
      return;
    }
    const bq = document.createElement("blockquote");
    bq.className = "md-blockquote";
    bq.appendChild(renderMarkdown(blockquoteLines.join("\n")));
    frag.appendChild(bq);
    blockquoteLines = [];
  };

  const flushList = () => {
    listStack = [];
  };

  for (const rawLine of lines) {
    const expanded = rawLine.replace(/\t/g, "  ");
    const trimmed = expanded.trim();

    if (!trimmed) {
      flushParagraph();
      flushBlockquote();
      flushList();
      continue;
    }

    // Blockquote
    const bqMatch = trimmed.match(/^>\s?(.*)$/);
    if (bqMatch) {
      flushParagraph();
      flushList();
      blockquoteLines.push(bqMatch[1]);
      continue;
    }
    flushBlockquote();

    // Horizontal rule (---, ***, ___, or spaced variants)
    if (/^(?:[-*_]\s*){3,}$/.test(trimmed)) {
      flushParagraph();
      flushList();
      const hr = document.createElement("hr");
      hr.className = "md-hr";
      frag.appendChild(hr);
      continue;
    }

    // Headings (# to #### -> h3 to h6)
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      flushParagraph();
      flushList();
      const level = headingMatch[1].length;
      const tag = `h${level + 2}`;
      const heading = document.createElement(tag);
      heading.className = `md-heading md-h${level}`;
      const text = headingMatch[2].replace(/\s+#+\s*$/, "").trim();
      heading.appendChild(renderInline(text));
      frag.appendChild(heading);
      continue;
    }

    // Unordered or ordered list item (with nesting via leading indentation)
    const ulMatch = expanded.match(/^(\s*)[-*+]\s+(.+)$/);
    const olMatch = !ulMatch ? expanded.match(/^(\s*)\d+\.\s+(.+)$/) : null;
    if (ulMatch || olMatch) {
      flushParagraph();
      const indent = (ulMatch ? ulMatch[1] : olMatch[1]).length;
      const type = ulMatch ? "ul" : "ol";
      const content = ulMatch ? ulMatch[2] : olMatch[2];

      while (listStack.length > 0 && indent < listStack[listStack.length - 1].indent) {
        listStack.pop();
      }

      if (
        listStack.length > 0 &&
        indent === listStack[listStack.length - 1].indent &&
        listStack[listStack.length - 1].type !== type
      ) {
        listStack.pop();
      }

      if (listStack.length === 0 || indent > listStack[listStack.length - 1].indent) {
        const newList = document.createElement(type);
        if (listStack.length === 0) {
          frag.appendChild(newList);
        } else {
          const parentList = listStack[listStack.length - 1].el;
          const parentTarget = parentList.lastElementChild || parentList;
          parentTarget.appendChild(newList);
        }
        listStack.push({ el: newList, type, indent });
      }

      const li = document.createElement("li");
      li.appendChild(renderInline(content));
      listStack[listStack.length - 1].el.appendChild(li);
      continue;
    }

    flushList();
    paragraphLines.push(trimmed);
  }

  flushParagraph();
  flushBlockquote();
  flushList();

  return frag;
}

/** Plain-language names for the two report types (internal keys stay "medical" / "research"). */
export const MODE_LABELS = { medical: "Disease", research: "Drug or gene" };

export function modeLabel(mode) {
  return MODE_LABELS[mode] || "Report";
}
