/**
 * Interactive magazine-quality report screen for AIMS.
 * Vanilla ES module; DOM APIs only (never innerHTML).
 */

import { api } from "./api.js";
import { renderChart, renderKeyNumbers } from "./charts.js";
import { createChat } from "./chat.js";
import { el, fmtDate, fmtNumber } from "./util.js";

const EVIDENCE_ORDER = {
  established: 0,
  emerging: 1,
  speculative: 2,
  insufficient: 3,
};

const EVIDENCE_META = {
  established: { label: "Established", cls: "is-established" },
  emerging: { label: "Emerging", cls: "is-emerging" },
  speculative: { label: "Speculative", cls: "is-speculative" },
  insufficient: { label: "Insufficient", cls: "is-insufficient" },
};

const INSIGHT_META = {
  takeaway: { label: "Key takeaway", icon: "◆" },
  breakthrough: { label: "Breakthrough", icon: "✦" },
  practice_point: { label: "Practice point", icon: "✚" },
  controversy: { label: "Controversy", icon: "⇄" },
  open_question: { label: "Open question", icon: "?" },
  on_the_horizon: { label: "On the horizon", icon: "◈" },
};

const STUDY_TYPE_ORDER = [
  "guideline",
  "meta_analysis",
  "systematic_review",
  "rct",
  "clinical_trial",
  "observational",
  "review",
  "case_report",
  "preprint",
  "other",
];

const STUDY_TYPE_LABELS = {
  guideline: "Guideline",
  meta_analysis: "Meta-analysis",
  systematic_review: "Systematic review",
  rct: "RCT",
  clinical_trial: "Clinical trial",
  observational: "Observational",
  review: "Review",
  case_report: "Case report",
  preprint: "Preprint",
  other: "Other",
};

const SOURCE_KIND_LABELS = {
  pubmed: "PubMed",
  clinicaltrials: "ClinicalTrials",
  openfda: "openFDA",
  pubchem: "PubChem",
  europepmc: "Europe PMC",
  opentargets: "Open Targets",
  faers: "FAERS",
  wikipedia: "Wikipedia",
};

const CATEGORY_LABELS = {
  rx: "Prescription (Rx)",
  vitamins: "Vitamins & Supplements",
  surgery: "Surgery & Procedures",
  genetics: "Genetics & Targeted",
  nutritional: "Nutritional & Lifestyle",
  alternative: "Alternative / Complementary",
  homeopathic: "Homeopathic",
};

const STATUS_LABELS = {
  RECRUITING: "Recruiting",
  NOT_YET_RECRUITING: "Not yet recruiting",
  ACTIVE_NOT_RECRUITING: "Active, not recruiting",
  COMPLETED: "Completed",
  TERMINATED: "Terminated",
  WITHDRAWN: "Withdrawn",
  SUSPENDED: "Suspended",
  ENROLLING_BY_INVITATION: "Enrolling by invitation",
  UNKNOWN: "Unknown",
};

function safeUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    const u = new URL(raw.trim());
    if (u.protocol === "http:" || u.protocol === "https:") return u.href;
  } catch (_e) {
    return null;
  }
  return null;
}

function prefersReducedMotion() {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function humanCategory(raw) {
  if (!raw) return "";
  const key = String(raw).trim().toLowerCase();
  return CATEGORY_LABELS[key] || String(raw).replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function humanStatus(raw) {
  if (!raw) return "Unknown";
  const up = String(raw).trim().toUpperCase();
  return STATUS_LABELS[up] || String(raw).replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
}

function humanSourceKind(kind) {
  return SOURCE_KIND_LABELS[kind] || String(kind || "Source");
}

function humanStudyType(raw) {
  if (!raw) return "";
  const key = String(raw).trim().toLowerCase();
  return STUDY_TYPE_LABELS[key] || String(raw).replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function humanInterventionType(raw) {
  if (!raw) return "";
  return String(raw)
    .trim()
    .replace(/_/g, " ")
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function fmtUsdCompact(amount) {
  const n = Number(amount);
  if (!Number.isFinite(n) || n <= 0) return "—";
  if (n >= 1e9) return `$${(n / 1e9).toFixed(n >= 1e10 ? 0 : 1)}B`;
  if (n >= 1e6) return `$${(n / 1e6).toFixed(n >= 1e7 ? 1 : 1).replace(/\.0$/, "")}M`;
  if (n >= 1e3) return `$${Math.round(n / 1e3)}K`;
  return `$${fmtNumber(Math.round(n))}`;
}

function statusPillClass(rawStatus) {
  const stKey = String(rawStatus || "UNKNOWN").toUpperCase();
  if (stKey === "RECRUITING" || stKey === "ENROLLING_BY_INVITATION") return "is-recruiting";
  if (stKey === "COMPLETED") return "is-completed";
  if (stKey === "TERMINATED" || stKey === "WITHDRAWN" || stKey === "SUSPENDED") return "is-stopped";
  return "is-neutral";
}

function summarizeFindingStudyTypes(sourceIds, sourcesMap) {
  if (!Array.isArray(sourceIds) || sourceIds.length === 0) return [];
  const counts = new Map();
  for (const sid of sourceIds) {
    const st = sourcesMap[sid]?.study_type;
    if (!st) continue;
    const key = String(st).trim().toLowerCase();
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return Array.from(counts.entries())
    .sort((a, b) => {
      const ia = STUDY_TYPE_ORDER.indexOf(a[0]);
      const ib = STUDY_TYPE_ORDER.indexOf(b[0]);
      const oa = ia === -1 ? 99 : ia;
      const ob = ib === -1 ? 99 : ib;
      if (oa !== ob) return oa - ob;
      return b[1] - a[1];
    })
    .slice(0, 3);
}

function formatAuthors(authors) {
  if (!Array.isArray(authors) || authors.length === 0) return "";
  if (authors.length <= 3) return authors.join(", ");
  return `${authors.slice(0, 3).join(", ")} et al.`;
}

function formatPhase(maxPhase) {
  if (maxPhase === null || maxPhase === undefined || maxPhase === "") return "—";
  const n = Number(maxPhase);
  if (!Number.isFinite(n)) return String(maxPhase);
  if (n >= 4) return "Phase 4 (Approved)";
  return `Phase ${Number.isInteger(n) ? n : n.toFixed(1)}`;
}

/**
 * Replicates Python Report.ordered_source_ids() exactly.
 */
function orderedSourceIds(report) {
  const sources = report?.sources || {};
  const seen = [];
  const seenSet = new Set();

  for (const section of report?.sections || []) {
    for (const finding of section.findings || []) {
      for (const sid of finding.source_ids || []) {
        if (Object.prototype.hasOwnProperty.call(sources, sid) && !seenSet.has(sid)) {
          seen.push(sid);
          seenSet.add(sid);
        }
      }
    }
    for (const sid of section.source_ids || []) {
      if (Object.prototype.hasOwnProperty.call(sources, sid) && !seenSet.has(sid)) {
        seen.push(sid);
        seenSet.add(sid);
      }
    }
  }

  for (const sid of Object.keys(sources)) {
    if (!seenSet.has(sid)) {
      seen.push(sid);
      seenSet.add(sid);
    }
  }

  return seen;
}

function hasChatQueryInHash() {
  const hash = window.location.hash || "";
  const qIdx = hash.indexOf("?");
  if (qIdx === -1) return false;
  const params = new URLSearchParams(hash.slice(qIdx + 1));
  return params.get("chat") === "1";
}

/**
 * Citation popover controller (click & hover + keyboard Esc/outside click).
 */
function createCitationPopover(report, sourceNumMap) {
  const sources = report?.sources || {};
  let activeAnchor = null;
  let hoverCloseTimer = null;
  let openedByClick = false;

  const pop = el("div", {
    class: "rp-cite-popover",
    role: "dialog",
    "aria-label": "Citation details",
    hidden: true,
  });

  document.body.appendChild(pop);

  function close(returnFocus = false) {
    if (hoverCloseTimer) {
      clearTimeout(hoverCloseTimer);
      hoverCloseTimer = null;
    }
    const prev = activeAnchor;
    activeAnchor = null;
    openedByClick = false;
    pop.hidden = true;
    if (returnFocus && prev && typeof prev.focus === "function") {
      prev.focus();
    }
  }

  function positionPopover(anchor) {
    const rect = anchor.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const pad = 12;

    let left = rect.left + rect.width / 2 - popRect.width / 2;
    left = Math.max(pad, Math.min(vw - popRect.width - pad, left));

    let top = rect.bottom + 8;
    if (top + popRect.height > vh - pad) {
      top = rect.top - popRect.height - 8;
    }
    if (top < pad) top = pad;

    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function open(sourceId, anchor, viaClick = true) {
    if (hoverCloseTimer) {
      clearTimeout(hoverCloseTimer);
      hoverCloseTimer = null;
    }

    const src = sources[sourceId];
    if (!src) {
      // Fallback for unknown source ID
      pop.textContent = "";
      pop.appendChild(
        el(
          "div",
          { class: "rp-pop-head" },
          el("span", { class: "rp-pop-num" }, sourceId),
          el("button", { type: "button", class: "rp-pop-close", "aria-label": "Close citation", onclick: () => close(true) }, "×")
        )
      );
      pop.appendChild(el("p", { class: "rp-pop-snippet" }, "Reference metadata not found in this report."));
      pop.hidden = false;
      activeAnchor = anchor;
      openedByClick = viaClick;
      if (anchor) positionPopover(anchor);
      return;
    }

    const num = sourceNumMap.get(sourceId);
    const authors = formatAuthors(src.authors);
    const venueParts = [src.journal, src.year ? String(src.year) : ""].filter(Boolean);
    const badges = [];
    if (src.is_preprint) badges.push(el("span", { class: "rp-badge rp-badge-warn" }, "Preprint"));
    if (src.open_access) badges.push(el("span", { class: "rp-badge rp-badge-ok" }, "Open access"));
    if (typeof src.cited_by === "number" && src.cited_by > 0) {
      badges.push(el("span", { class: "rp-badge" }, `Cited ${fmtNumber(src.cited_by)}`));
    }

    const snippet = (src.snippet || "").trim();
    const shortSnippet = snippet.length > 260 ? `${snippet.slice(0, 257).trimEnd()}…` : snippet;
    const href = safeUrl(src.url);

    pop.textContent = "";
    pop.appendChild(
      el(
        "div",
        { class: "rp-pop-head" },
        el(
          "div",
          { class: "rp-pop-id-row" },
          num ? el("span", { class: "rp-pop-num" }, `[${num}]`) : null,
          el("span", { class: "rp-badge rp-badge-kind" }, humanSourceKind(src.kind)),
          el("span", { class: "rp-pop-sid" }, src.id)
        ),
        el(
          "button",
          {
            type: "button",
            class: "rp-pop-close",
            "aria-label": "Close citation",
            onclick: () => close(true),
          },
          "×"
        )
      )
    );
    pop.appendChild(el("h4", { class: "rp-pop-title" }, src.title || src.id));
    if (authors) pop.appendChild(el("div", { class: "rp-pop-authors" }, authors));
    if (venueParts.length > 0) {
      pop.appendChild(el("div", { class: "rp-pop-venue" }, venueParts.join(" · ")));
    }
    if (badges.length > 0) {
      pop.appendChild(el("div", { class: "rp-pop-badges" }, ...badges));
    }
    if (shortSnippet) {
      pop.appendChild(el("p", { class: "rp-pop-snippet" }, shortSnippet));
    }
    if (href) {
      pop.appendChild(
        el(
          "div",
          { class: "rp-pop-actions" },
          el(
            "a",
            {
              href,
              target: "_blank",
              rel: "noopener noreferrer",
              class: "rp-pop-link",
            },
            "Open source ↗"
          )
        )
      );
    }

    pop.hidden = false;
    activeAnchor = anchor;
    openedByClick = viaClick;
    if (anchor) positionPopover(anchor);
  }

  function scheduleHoverClose() {
    if (openedByClick) return;
    if (hoverCloseTimer) clearTimeout(hoverCloseTimer);
    hoverCloseTimer = setTimeout(() => {
      if (!openedByClick) close(false);
    }, 180);
  }

  pop.addEventListener("mouseenter", () => {
    if (hoverCloseTimer) {
      clearTimeout(hoverCloseTimer);
      hoverCloseTimer = null;
    }
  });
  pop.addEventListener("mouseleave", scheduleHoverClose);

  function onDocClick(e) {
    if (pop.hidden) return;
    if (pop.contains(e.target)) return;
    if (activeAnchor && activeAnchor.contains(e.target)) return;
    close(false);
  }

  function onKeyDown(e) {
    if (e.key === "Escape" && !pop.hidden) {
      e.preventDefault();
      close(true);
    }
  }

  function onScrollOrResize() {
    if (!pop.hidden && activeAnchor) {
      positionPopover(activeAnchor);
    }
  }

  document.addEventListener("click", onDocClick);
  window.addEventListener("keydown", onKeyDown);
  window.addEventListener("scroll", onScrollOrResize, { passive: true });
  window.addEventListener("resize", onScrollOrResize, { passive: true });

  function makeChip(sourceId) {
    const num = sourceNumMap.get(sourceId);
    const src = sources[sourceId];
    const label = num ? `[${num}]` : `[${sourceId}]`;
    const btn = el(
      "button",
      {
        type: "button",
        class: "rp-cite-chip",
        "aria-label": src ? `Citation ${num || sourceId}: ${src.title}` : `Citation ${sourceId}`,
        onclick: (e) => {
          e.stopPropagation();
          if (!pop.hidden && activeAnchor === btn && openedByClick) {
            close(false);
          } else {
            open(sourceId, btn, true);
          }
        },
        onmouseenter: () => {
          if (!openedByClick) open(sourceId, btn, false);
        },
        onmouseleave: () => {
          scheduleHoverClose();
        },
      },
      label
    );
    return btn;
  }

  function destroy() {
    if (hoverCloseTimer) clearTimeout(hoverCloseTimer);
    document.removeEventListener("click", onDocClick);
    window.removeEventListener("keydown", onKeyDown);
    window.removeEventListener("scroll", onScrollOrResize);
    window.removeEventListener("resize", onScrollOrResize);
    pop.remove();
  }

  return { open, close, makeChip, destroy };
}

/**
 * Lightbox modal for gallery and inline figures.
 */
function createLightbox(mode, slug) {
  let items = [];
  let index = 0;
  let lastTrigger = null;

  const imgEl = el("img", { class: "rp-lb-img", alt: "" });
  const titleEl = el("h3", { class: "rp-lb-title" });
  const captionEl = el("p", { class: "rp-lb-caption" });
  const metaEl = el("div", { class: "rp-lb-meta" });
  const counterEl = el("span", { class: "rp-lb-counter" });

  const prevBtn = el(
    "button",
    {
      type: "button",
      class: "rp-lb-nav rp-lb-prev",
      "aria-label": "Previous image",
      onclick: () => step(-1),
    },
    "‹"
  );
  const nextBtn = el(
    "button",
    {
      type: "button",
      class: "rp-lb-nav rp-lb-next",
      "aria-label": "Next image",
      onclick: () => step(1),
    },
    "›"
  );
  const closeBtn = el(
    "button",
    {
      type: "button",
      class: "rp-lb-close",
      "aria-label": "Close lightbox",
      onclick: () => close(),
    },
    "×"
  );

  const modal = el(
    "div",
    {
      class: "rp-lightbox",
      role: "dialog",
      "aria-modal": "true",
      "aria-label": "Image viewer",
      hidden: true,
      onclick: (e) => {
        if (e.target === modal) close();
      },
    },
    el(
      "div",
      { class: "rp-lb-dialog" },
      el("div", { class: "rp-lb-top" }, counterEl, closeBtn),
      el("div", { class: "rp-lb-stage" }, prevBtn, imgEl, nextBtn),
      el("div", { class: "rp-lb-info" }, titleEl, captionEl, metaEl)
    )
  );

  document.body.appendChild(modal);

  function render() {
    const img = items[index];
    if (!img) return;
    imgEl.src = api.imageUrl(mode, slug, img.filename);
    imgEl.alt = img.caption || img.title || "Report image";
    titleEl.textContent = img.title || "";
    captionEl.textContent = img.caption || "";
    captionEl.hidden = !img.caption;
    counterEl.textContent = items.length > 1 ? `${index + 1} / ${items.length}` : "";
    prevBtn.hidden = items.length <= 1;
    nextBtn.hidden = items.length <= 1;

    metaEl.textContent = "";
    const creditParts = [img.credit, img.license].filter(Boolean);
    if (creditParts.length > 0) {
      metaEl.appendChild(el("span", { class: "rp-lb-credit" }, creditParts.join(" · ")));
    }
    const href = safeUrl(img.source_url);
    if (href) {
      metaEl.appendChild(
        el(
          "a",
          {
            href,
            target: "_blank",
            rel: "noopener noreferrer",
            class: "rp-lb-source-link",
          },
          "View source ↗"
        )
      );
    }
  }

  function step(delta) {
    if (items.length <= 1) return;
    index = (index + delta + items.length) % items.length;
    render();
  }

  function open(list, startIndex = 0, triggerEl = null) {
    items = list;
    index = Math.max(0, Math.min(startIndex, list.length - 1));
    lastTrigger =
      triggerEl instanceof HTMLElement
        ? triggerEl
        : document.activeElement instanceof HTMLElement
          ? document.activeElement
          : null;
    render();
    modal.hidden = false;
    closeBtn.focus();
  }

  function close() {
    if (modal.hidden) return;
    modal.hidden = true;
    if (lastTrigger && typeof lastTrigger.focus === "function") {
      lastTrigger.focus();
    }
  }

  function onKeyDown(e) {
    if (modal.hidden) return;
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      step(-1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      step(1);
    }
  }

  window.addEventListener("keydown", onKeyDown);

  return {
    open,
    close,
    destroy() {
      window.removeEventListener("keydown", onKeyDown);
      modal.remove();
    },
  };
}

function buildHero(report, mode, slug, onOpenChat) {
  const heroImg = (report.images || []).find((img) => img.role === "hero" && img.filename);
  const modeLabel = report.mode === "research" ? "Research" : "Medical";
  const providerText =
    report.provider && report.provider !== "none"
      ? report.model
        ? `${report.provider} · ${report.model}`
        : report.provider
      : "Evidence-only (no AI)";

  // Download dropdown
  let menuOpen = false;
  const dlMenu = el(
    "div",
    { class: "rp-dropdown-menu", role: "menu", hidden: true },
    ...[
      { fmt: "pdf", label: "PDF document (.pdf)" },
      { fmt: "md", label: "Markdown (.md)" },
      { fmt: "json", label: "Structured JSON (.json)" },
      { fmt: "html", label: "Standalone HTML (.html)" },
    ].map((item) =>
      el(
        "a",
        {
          href: api.downloadUrl(mode, slug, item.fmt),
          class: "rp-dropdown-item",
          role: "menuitem",
          download: "",
          onclick: () => setMenu(false),
        },
        item.label
      )
    )
  );

  const dlBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-secondary",
      "aria-haspopup": "menu",
      "aria-expanded": "false",
      onclick: (e) => {
        e.stopPropagation();
        setMenu(!menuOpen);
      },
    },
    "Download ▾"
  );

  function setMenu(next) {
    menuOpen = next;
    dlMenu.hidden = !next;
    dlBtn.setAttribute("aria-expanded", String(next));
  }

  const onOutsideMenu = (e) => {
    if (menuOpen && !dlWrap.contains(e.target)) setMenu(false);
  };
  const onMenuEsc = (e) => {
    if (menuOpen && e.key === "Escape") {
      setMenu(false);
      dlBtn.focus();
    }
  };
  document.addEventListener("click", onOutsideMenu);
  window.addEventListener("keydown", onMenuEsc);

  const dlWrap = el("div", { class: "rp-dropdown" }, dlBtn, dlMenu);

  // Copy link button
  const copyBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-secondary",
      onclick: async () => {
        try {
          await navigator.clipboard.writeText(window.location.href);
          copyBtn.textContent = "Link copied";
          setTimeout(() => {
            copyBtn.textContent = "Copy link";
          }, 1800);
        } catch (_e) {
          copyBtn.textContent = "Copy failed";
          setTimeout(() => {
            copyBtn.textContent = "Copy link";
          }, 1800);
        }
      },
    },
    "Copy link"
  );

  const askBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-primary",
      onclick: () => onOpenChat(),
    },
    "Ask AI"
  );

  const isStructureHero = Boolean(heroImg && heroImg.kind === "pubchem_structure");
  let heroBg = null;
  let structureCard = null;
  let creditCorner = null;
  if (heroImg) {
    if (isStructureHero) {
      structureCard = el(
        "div",
        { class: "rp-hero-structure-card" },
        el("img", {
          src: api.imageUrl(mode, slug, heroImg.filename),
          alt: heroImg.caption || heroImg.title || report.topic,
          class: "rp-hero-structure-img",
        })
      );
    } else {
      heroBg = el("img", {
        src: api.imageUrl(mode, slug, heroImg.filename),
        alt: heroImg.title || report.topic,
        class: "rp-hero-bg-img",
      });
    }
    const creditLabel = [heroImg.credit, heroImg.license].filter(Boolean).join(" · ") || "Image source";
    const srcHref = safeUrl(heroImg.source_url);
    creditCorner = srcHref
      ? el(
          "a",
          {
            href: srcHref,
            target: "_blank",
            rel: "noopener noreferrer",
            class: "rp-hero-credit",
          },
          creditLabel
        )
      : el("span", { class: "rp-hero-credit" }, creditLabel);
  }

  const heroClass = !heroImg
    ? "rp-hero is-mesh"
    : isStructureHero
      ? "rp-hero is-mesh is-structure"
      : "rp-hero has-image";

  const heroText = el(
    "div",
    { class: "rp-hero-text" },
    el(
      "div",
      { class: "rp-hero-meta" },
      el("span", { class: `rp-mode-badge is-${report.mode || "medical"}` }, modeLabel),
      report.generated_at ? el("span", { class: "rp-hero-meta-item" }, fmtDate(report.generated_at)) : null,
      el("span", { class: "rp-hero-meta-item rp-hero-provider" }, providerText)
    ),
    el("h1", { class: "rp-hero-title" }, report.topic || "Untitled Report"),
    report.overview ? el("p", { class: "rp-hero-overview" }, report.overview) : null,
    el("div", { class: "rp-hero-actions" }, askBtn, dlWrap, copyBtn)
  );

  const hero = el(
    "header",
    { class: heroClass },
    heroBg,
    el("div", { class: "rp-hero-scrim", "aria-hidden": "true" }),
    el("div", { class: "rp-hero-inner" }, heroText, structureCard),
    creditCorner
  );

  return {
    element: hero,
    cleanup() {
      document.removeEventListener("click", onOutsideMenu);
      window.removeEventListener("keydown", onMenuEsc);
    },
  };
}

function buildInsightsBlock(report, citePop) {
  const insights = report.insights;
  const items = Array.isArray(insights?.items) ? insights.items : [];
  const hasInsights = Boolean(insights && (insights.headline || items.length > 0));

  const section = el("section", {
    id: "rp-sec-insights",
    class: "rp-block rp-insights-block rp-reveal",
    "aria-labelledby": "rp-heading-insights",
  });

  if (!hasInsights) {
    section.appendChild(
      el(
        "div",
        { class: "rp-callout rp-callout-info" },
        el("h2", { id: "rp-heading-insights", class: "rp-callout-title" }, "AI synthesis was off for this report"),
        el(
          "p",
          { class: "rp-callout-body" },
          "This is an evidence-only report compiled directly from public biomedical databases. To generate headline takeaways, breakthroughs, and graded findings, select an AI provider from the switcher in the top bar and re-run with AI synthesis enabled."
        )
      )
    );
    return section;
  }

  section.appendChild(el("h2", { id: "rp-heading-insights", class: "rp-block-heading" }, "Key Insights"));

  if (insights.headline) {
    section.appendChild(
      el(
        "blockquote",
        { class: "rp-bottom-line" },
        el("span", { class: "rp-bottom-line-eyebrow" }, "The bottom line"),
        el("p", { class: "rp-bottom-line-text" }, insights.headline)
      )
    );
  }

  if (items.length > 0) {
    const presentKinds = [];
    for (const kind of Object.keys(INSIGHT_META)) {
      if (items.some((it) => it.kind === kind)) presentKinds.push(kind);
    }

    let activeKind = "all";
    const filterRow = el("div", { class: "rp-pill-row", role: "group", "aria-label": "Filter insights by kind" });
    const grid = el("div", { class: "rp-insights-grid" });

    function renderGrid() {
      grid.textContent = "";
      const visible = activeKind === "all" ? items : items.filter((it) => it.kind === activeKind);
      visible.forEach((item) => {
        const meta = INSIGHT_META[item.kind] || { label: item.kind, icon: "•" };
        const cites = Array.isArray(item.source_ids) ? item.source_ids : [];
        grid.appendChild(
          el(
            "article",
            { class: `rp-insight-card is-${item.kind || "takeaway"}` },
            el(
              "div",
              { class: "rp-insight-top" },
              el(
                "span",
                { class: "rp-insight-kind" },
                el("span", { class: "rp-insight-icon", "aria-hidden": "true" }, meta.icon),
                meta.label
              ),
              item.unverified
                ? el("span", { class: "rp-badge rp-badge-warn", title: "Citation could not be automatically verified" }, "Unverified")
                : null
            ),
            el("h3", { class: "rp-insight-title" }, item.title || ""),
            el("p", { class: "rp-insight-text" }, item.text || ""),
            cites.length > 0
              ? el("div", { class: "rp-cite-row" }, ...cites.map((sid) => citePop.makeChip(sid)))
              : null
          )
        );
      });
    }

    if (presentKinds.length > 1) {
      const pills = [
        { key: "all", label: `All (${items.length})` },
        ...presentKinds.map((k) => ({
          key: k,
          label: `${INSIGHT_META[k].label} (${items.filter((i) => i.kind === k).length})`,
        })),
      ];
      const pillButtons = [];
      pills.forEach((p) => {
        const btn = el(
          "button",
          {
            type: "button",
            class: `rp-pill${p.key === "all" ? " is-active" : ""}`,
            "aria-pressed": String(p.key === "all"),
            onclick: () => {
              activeKind = p.key;
              pillButtons.forEach((b) => {
                const on = b.dataset.kind === activeKind;
                b.classList.toggle("is-active", on);
                b.setAttribute("aria-pressed", String(on));
              });
              renderGrid();
            },
            dataset: { kind: p.key },
          },
          p.label
        );
        pillButtons.push(btn);
        filterRow.appendChild(btn);
      });
      section.appendChild(filterRow);
    }

    renderGrid();
    section.appendChild(grid);
  }

  return section;
}

function buildAtAGlanceBlock(report, cleanups) {
  const keyNumbers = Array.isArray(report.key_numbers) ? report.key_numbers : [];
  const topCharts = (report.charts || []).filter((c) => !c.section_key);
  if (keyNumbers.length === 0 && topCharts.length === 0) return null;

  const section = el(
    "section",
    {
      id: "rp-sec-glance",
      class: "rp-block rp-glance-block rp-reveal",
      "aria-labelledby": "rp-heading-glance",
    },
    el("h2", { id: "rp-heading-glance", class: "rp-block-heading" }, "At a Glance")
  );

  if (keyNumbers.length > 0) {
    const kpiWrap = el("div", { class: "rp-kpi-wrap" });
    section.appendChild(kpiWrap);
    cleanups.push(renderKeyNumbers(kpiWrap, keyNumbers));
  }

  if (topCharts.length > 0) {
    const chartGrid = el("div", { class: "rp-charts-grid" });
    section.appendChild(chartGrid);
    topCharts.forEach((chart) => {
      cleanups.push(renderChart(chartGrid, chart));
    });
  }

  return section;
}

function buildPlainLanguageBlock(resources) {
  if (!Array.isArray(resources) || resources.length === 0) return null;

  const grid = el("div", { class: "rp-plain-grid" });
  resources.forEach((res) => {
    const summaryText = String(res.summary || "").trim();
    const isLong = summaryText.length > 260;
    const summaryEl = el("p", { class: `rp-plain-summary${isLong ? " is-clamped" : ""}` }, summaryText);

    let toggleBtn = null;
    if (isLong) {
      let expanded = false;
      toggleBtn = el(
        "button",
        {
          type: "button",
          class: "rp-btn-ghost-sm rp-plain-toggle",
          "aria-expanded": "false",
          onclick: () => {
            expanded = !expanded;
            summaryEl.classList.toggle("is-clamped", !expanded);
            toggleBtn.setAttribute("aria-expanded", String(expanded));
            toggleBtn.textContent = expanded ? "Show less" : "Read more";
          },
        },
        "Read more"
      );
    }

    const href = safeUrl(res.url);
    const orgRaw = String(res.organization || "").trim();
    const creditLabel =
      !orgRaw || orgRaw.toLowerCase() === "medlineplus"
        ? "MedlinePlus (U.S. National Library of Medicine)"
        : orgRaw;

    const creditNode = href
      ? el(
          "a",
          {
            href,
            target: "_blank",
            rel: "noopener noreferrer",
            class: "rp-plain-credit-link",
          },
          `${creditLabel} ↗`
        )
      : el("span", { class: "rp-plain-credit-text" }, creditLabel);

    grid.appendChild(
      el(
        "article",
        { class: "rp-plain-card" },
        el("h3", { class: "rp-plain-title" }, res.title || "Patient information"),
        summaryText ? summaryEl : null,
        el("div", { class: "rp-plain-footer" }, toggleBtn, creditNode)
      )
    );
  });

  return el(
    "section",
    {
      id: "rp-sec-plain",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-plain",
    },
    el("h2", { id: "rp-heading-plain", class: "rp-block-heading" }, "In Plain Language"),
    grid
  );
}

function buildPipelineBlock(pipelineTrials) {
  if (!Array.isArray(pipelineTrials) || pipelineTrials.length === 0) return null;

  const lanes = ["Phase 2", "Phase 2/3", "Phase 3"];
  const allInterventionTypes = Array.from(
    new Set(
      pipelineTrials
        .flatMap((t) => (Array.isArray(t.intervention_types) ? t.intervention_types : []))
        .map((v) => String(v || "").trim().toUpperCase())
        .filter(Boolean)
    )
  ).sort();

  let statusFilter = "all";
  let typeFilter = "all";

  const statusOptions = [
    { key: "all", label: "All" },
    { key: "recruiting", label: "Recruiting" },
    { key: "active", label: "Active" },
    { key: "completed_results", label: "Completed with results" },
  ];

  const statusBtns = [];
  const statusRow = el("div", {
    class: "rp-pill-row",
    role: "group",
    "aria-label": "Filter pipeline trials by status",
  });
  statusOptions.forEach((opt) => {
    const btn = el(
      "button",
      {
        type: "button",
        class: `rp-pill${opt.key === "all" ? " is-active" : ""}`,
        "aria-pressed": String(opt.key === "all"),
        dataset: { status: opt.key },
        onclick: () => {
          statusFilter = opt.key;
          statusBtns.forEach((b) => {
            const on = b.dataset.status === statusFilter;
            b.classList.toggle("is-active", on);
            b.setAttribute("aria-pressed", String(on));
          });
          renderBoard();
        },
      },
      opt.label
    );
    statusBtns.push(btn);
    statusRow.appendChild(btn);
  });

  const typeBtns = [];
  let typeRow = null;
  if (allInterventionTypes.length > 0) {
    typeRow = el("div", {
      class: "rp-pill-row",
      role: "group",
      "aria-label": "Filter pipeline trials by intervention type",
    });
    [{ key: "all", label: "All interventions" }, ...allInterventionTypes.map((k) => ({ key: k, label: humanInterventionType(k) }))].forEach(
      (opt) => {
        const btn = el(
          "button",
          {
            type: "button",
            class: `rp-pill${opt.key === "all" ? " is-active" : ""}`,
            "aria-pressed": String(opt.key === "all"),
            dataset: { itype: opt.key },
            onclick: () => {
              typeFilter = opt.key;
              typeBtns.forEach((b) => {
                const on = b.dataset.itype === typeFilter;
                b.classList.toggle("is-active", on);
                b.setAttribute("aria-pressed", String(on));
              });
              renderBoard();
            },
          },
          opt.label
        );
        typeBtns.push(btn);
        typeRow.appendChild(btn);
      }
    );
  }

  const board = el("div", { class: "rp-pipeline-board" });

  function matchesStatus(t) {
    if (statusFilter === "all") return true;
    const st = String(t.status || "").trim().toUpperCase();
    if (statusFilter === "recruiting") {
      return st === "RECRUITING" || st === "NOT_YET_RECRUITING" || st === "ENROLLING_BY_INVITATION";
    }
    if (statusFilter === "active") {
      return st === "ACTIVE_NOT_RECRUITING" || st === "ACTIVE";
    }
    if (statusFilter === "completed_results") {
      return st === "COMPLETED" && Boolean(t.has_results);
    }
    return true;
  }

  function matchesType(t) {
    if (typeFilter === "all") return true;
    const types = Array.isArray(t.intervention_types)
      ? t.intervention_types.map((v) => String(v || "").trim().toUpperCase())
      : [];
    return types.includes(typeFilter);
  }

  function normalizeLane(phase) {
    const p = String(phase || "").trim().toLowerCase();
    if (p.includes("2") && p.includes("3")) return "Phase 2/3";
    if (p.includes("3")) return "Phase 3";
    return "Phase 2";
  }

  function renderBoard() {
    board.textContent = "";
    const filtered = pipelineTrials.filter((t) => matchesStatus(t) && matchesType(t));

    lanes.forEach((laneName) => {
      const laneTrials = filtered.filter((t) => normalizeLane(t.phase) === laneName);
      const laneList = el("div", { class: "rp-pipeline-lane-list" });

      if (laneTrials.length === 0) {
        laneList.appendChild(el("p", { class: "rp-pipeline-empty" }, "No matching trials in this phase."));
      } else {
        laneTrials.forEach((t) => {
          const href =
            safeUrl(t.url) ||
            (t.nct_id ? `https://clinicaltrials.gov/study/${encodeURIComponent(t.nct_id)}` : null);
          const stCls = statusPillClass(t.status);
          const stLabel = humanStatus(t.status);
          const interventions = Array.isArray(t.interventions) ? t.interventions.filter(Boolean).slice(0, 4) : [];
          const enrollmentText =
            typeof t.enrollment === "number" && t.enrollment > 0 ? `Enrollment: ${fmtNumber(t.enrollment)}` : null;
          const compText = t.completion_date ? `Completion: ${fmtDate(t.completion_date)}` : null;

          laneList.appendChild(
            el(
              "article",
              { class: "rp-pipeline-card" },
              el(
                "div",
                { class: "rp-pipeline-card-top" },
                el("span", { class: `rp-status-pill ${stCls}` }, stLabel),
                t.has_results ? el("span", { class: "rp-badge rp-badge-ok" }, "Results posted") : null
              ),
              el("h4", { class: "rp-pipeline-card-title" }, t.title || t.nct_id || "Clinical trial"),
              interventions.length > 0
                ? el(
                    "div",
                    { class: "rp-pipeline-chips" },
                    ...interventions.map((iv) => el("span", { class: "rp-cat-chip" }, iv))
                  )
                : null,
              t.sponsor ? el("div", { class: "rp-pipeline-sponsor" }, t.sponsor) : null,
              enrollmentText || compText
                ? el(
                    "div",
                    { class: "rp-pipeline-meta" },
                    enrollmentText ? el("span", null, enrollmentText) : null,
                    compText ? el("span", null, compText) : null
                  )
                : null,
              href
                ? el(
                    "div",
                    { class: "rp-pipeline-card-foot" },
                    el(
                      "a",
                      {
                        href,
                        target: "_blank",
                        rel: "noopener noreferrer",
                        class: "rp-mono-link rp-pipeline-link",
                      },
                      `${t.nct_id || "ClinicalTrials.gov"} ↗`
                    )
                  )
                : null
            )
          );
        });
      }

      board.appendChild(
        el(
          "div",
          { class: "rp-pipeline-lane" },
          el(
            "div",
            { class: "rp-pipeline-lane-head" },
            el("h3", { class: "rp-pipeline-lane-title" }, laneName),
            el("span", { class: "rp-badge" }, String(laneTrials.length))
          ),
          laneList
        )
      );
    });
  }

  renderBoard();

  return el(
    "section",
    {
      id: "rp-sec-pipeline",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-pipeline",
    },
    el("h2", { id: "rp-heading-pipeline", class: "rp-block-heading" }, "Treatment Pipeline"),
    el(
      "p",
      { class: "rp-block-note" },
      "Listing a trial is not an endorsement; ask a clinician before considering enrolment."
    ),
    statusRow,
    typeRow,
    board
  );
}

function buildApprovalsBlock(approvals) {
  if (!Array.isArray(approvals) || approvals.length === 0) return null;

  const sorted = [...approvals].sort((a, b) => {
    const da = String(a.approval_date || a.latest_action_date || "");
    const db = String(b.approval_date || b.latest_action_date || "");
    return db.localeCompare(da);
  });

  const byYear = new Map();
  sorted.forEach((item) => {
    const rawDate = String(item.approval_date || item.latest_action_date || "");
    const m = rawDate.match(/^(\d{4})/);
    const year = m ? m[1] : "Unknown year";
    if (!byYear.has(year)) byYear.set(year, []);
    byYear.get(year).push(item);
  });

  const timeline = el("div", { class: "rp-approvals-timeline" });

  for (const [year, items] of byYear.entries()) {
    const list = el("ul", { class: "rp-approvals-list" });
    items.forEach((a) => {
      const href = safeUrl(a.url);
      const formParts = [a.dosage_form, a.route].filter(Boolean).join(" · ");
      const actionParts = [
        a.latest_action,
        a.latest_action_date ? fmtDate(a.latest_action_date) : "",
      ]
        .filter(Boolean)
        .join(" · ");

      list.appendChild(
        el(
          "li",
          { class: "rp-approval-item" },
          el(
            "div",
            { class: "rp-approval-top" },
            el(
              "div",
              { class: "rp-approval-names" },
              el("strong", { class: "rp-approval-brand" }, a.brand_name || a.generic_name || "FDA Approval"),
              a.generic_name && a.brand_name && a.generic_name.toLowerCase() !== a.brand_name.toLowerCase()
                ? el("span", { class: "rp-approval-generic" }, a.generic_name)
                : null
            ),
            a.application_number
              ? el("span", { class: "rp-badge rp-mono-badge" }, a.application_number)
              : null
          ),
          el(
            "div",
            { class: "rp-approval-meta" },
            a.sponsor ? el("span", null, a.sponsor) : null,
            a.approval_date ? el("span", null, `Approved: ${fmtDate(a.approval_date)}`) : null,
            formParts ? el("span", null, formParts) : null
          ),
          actionParts ? el("div", { class: "rp-approval-action" }, `Latest action: ${actionParts}`) : null,
          href
            ? el(
                "div",
                { class: "rp-approval-foot" },
                el(
                  "a",
                  {
                    href,
                    target: "_blank",
                    rel: "noopener noreferrer",
                    class: "rp-approval-link",
                  },
                  "View on Drugs@FDA ↗"
                )
              )
            : null
        )
      );
    });

    timeline.appendChild(
      el(
        "div",
        { class: "rp-approval-year-group" },
        el("h3", { class: "rp-approval-year" }, year),
        list
      )
    );
  }

  return el(
    "section",
    {
      id: "rp-sec-approvals",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-approvals",
    },
    el("h2", { id: "rp-heading-approvals", class: "rp-block-heading" }, "FDA Approvals"),
    el(
      "p",
      { class: "rp-block-note" },
      "U.S. FDA records only; approval for one use does not mean approval for this condition."
    ),
    timeline
  );
}

function buildFundedResearchBlock(projects) {
  if (!Array.isArray(projects) || projects.length === 0) return null;

  const totalAward = projects.reduce((acc, p) => acc + (Number(p.award_amount) || 0), 0);
  let sortCol = "award";
  let sortDir = -1;

  const sortSelect = el(
    "select",
    {
      class: "rp-select",
      "aria-label": "Sort funded research projects",
      onchange: () => {
        if (sortSelect.value === "award") {
          sortCol = "award";
          sortDir = -1;
        } else if (sortSelect.value === "year") {
          sortCol = "year";
          sortDir = -1;
        }
        renderRows();
      },
    },
    el("option", { value: "award" }, "Sort: Highest award"),
    el("option", { value: "year" }, "Sort: Most recent year")
  );

  const totalBadge = el(
    "div",
    { class: "rp-funding-total" },
    el("span", { class: "rp-funding-total-label" }, "Total listed funding:"),
    el("strong", { class: "rp-funding-total-val" }, totalAward > 0 ? fmtUsdCompact(totalAward) : "—"),
    el("span", { class: "rp-filter-count" }, `(${projects.length} ${projects.length === 1 ? "project" : "projects"})`)
  );

  const tbody = el("tbody");

  function makeSortTh(col, label) {
    return el(
      "th",
      { scope: "col" },
      el(
        "button",
        {
          type: "button",
          class: "rp-sort-th-btn",
          onclick: () => {
            if (sortCol === col) sortDir = -sortDir;
            else {
              sortCol = col;
              sortDir = -1;
            }
            sortSelect.value = col;
            renderRows();
          },
        },
        label
      )
    );
  }

  function renderRows() {
    tbody.textContent = "";
    const sorted = [...projects].sort((a, b) => {
      if (sortCol === "year") {
        const diff = (Number(a.fiscal_year) || 0) - (Number(b.fiscal_year) || 0);
        if (diff !== 0) return diff * sortDir;
        return ((Number(b.award_amount) || 0) - (Number(a.award_amount) || 0));
      }
      const diff = (Number(a.award_amount) || 0) - (Number(b.award_amount) || 0);
      if (diff !== 0) return diff * sortDir;
      return (Number(b.fiscal_year) || 0) - (Number(a.fiscal_year) || 0);
    });

    sorted.forEach((p) => {
      const href = safeUrl(p.url);
      const pis = Array.isArray(p.principal_investigators) && p.principal_investigators.length > 0
        ? p.principal_investigators.slice(0, 3).join(", ") + (p.principal_investigators.length > 3 ? " et al." : "")
        : "—";
      const summaryText = String(p.summary || "").trim();

      const titleCell = el(
        "th",
        { scope: "row", class: "rp-funding-title-cell" },
        el(
          "div",
          { class: "rp-funding-title-row" },
          href
            ? el("a", { href, target: "_blank", rel: "noopener noreferrer" }, p.title || p.project_num || "NIH Project")
            : el("span", null, p.title || p.project_num || "NIH Project")
        ),
        p.project_num ? el("div", { class: "rp-funding-proj-num" }, p.project_num) : null,
        summaryText
          ? el(
              "details",
              { class: "rp-funding-summary-details" },
              el("summary", { class: "rp-funding-summary-toggle" }, "Project summary"),
              el("p", { class: "rp-funding-summary-text" }, summaryText)
            )
          : null
      );

      tbody.appendChild(
        el(
          "tr",
          null,
          titleCell,
          el("td", null, p.organization || "—"),
          el("td", null, pis),
          el("td", null, p.institute || "—"),
          el("td", { class: "rp-num-cell" }, p.fiscal_year ? String(p.fiscal_year) : "—"),
          el("td", { class: "rp-num-cell rp-funding-award-cell" }, fmtUsdCompact(p.award_amount))
        )
      );
    });
  }

  renderRows();

  return el(
    "section",
    {
      id: "rp-sec-funding",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-funding",
    },
    el("h2", { id: "rp-heading-funding", class: "rp-block-heading" }, "Funded Research"),
    el("div", { class: "rp-sub-toolbar rp-funding-toolbar" }, totalBadge, sortSelect),
    el(
      "div",
      { class: "rp-table-card" },
      el(
        "table",
        { class: "rp-data-table" },
        el(
          "thead",
          null,
          el(
            "tr",
            null,
            el("th", { scope: "col" }, "Project"),
            el("th", { scope: "col" }, "Organization"),
            el("th", { scope: "col" }, "PIs"),
            el("th", { scope: "col" }, "Institute"),
            makeSortTh("year", "FY"),
            makeSortTh("award", "Award")
          )
        ),
        tbody
      )
    )
  );
}

function buildCompoundBlock(compound) {
  if (!compound || typeof compound !== "object") return null;
  const entries = Object.entries(compound).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== ""
  );
  if (entries.length === 0) return null;

  const list = el("dl", { class: "rp-compound-grid" });
  entries.forEach(([key, val]) => {
    const label = key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
    const text = Array.isArray(val) ? val.join(", ") : typeof val === "object" ? JSON.stringify(val) : String(val);
    const isUrl = typeof val === "string" && safeUrl(val);
    list.appendChild(
      el(
        "div",
        { class: "rp-compound-item" },
        el("dt", { class: "rp-compound-dt" }, label),
        el(
          "dd",
          { class: "rp-compound-dd" },
          isUrl
            ? el("a", { href: isUrl, target: "_blank", rel: "noopener noreferrer" }, text)
            : text
        )
      )
    );
  });

  return el(
    "section",
    {
      id: "rp-sec-compound",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-compound",
    },
    el("h2", { id: "rp-heading-compound", class: "rp-block-heading" }, "Compound Facts"),
    el("div", { class: "rp-card" }, list)
  );
}

function buildGenesBlock(genes) {
  if (!Array.isArray(genes) || genes.length === 0) return null;
  const sorted = [...genes].sort((a, b) => (b.score || 0) - (a.score || 0));

  const tbody = el("tbody");
  sorted.forEach((g) => {
    const score = Math.max(0, Math.min(1, Number(g.score || 0)));
    const href = safeUrl(g.url);
    tbody.appendChild(
      el(
        "tr",
        null,
        el(
          "th",
          { scope: "row", class: "rp-gene-symbol" },
          href
            ? el("a", { href, target: "_blank", rel: "noopener noreferrer" }, g.symbol)
            : g.symbol
        ),
        el("td", null, g.name || "—"),
        el(
          "td",
          { class: "rp-score-cell" },
          el(
            "div",
            { class: "rp-score-bar-wrap" },
            el(
              "div",
              { class: "rp-score-track", "aria-hidden": "true" },
              el("div", { class: "rp-score-fill", style: { width: `${Math.round(score * 100)}%` } })
            ),
            el("span", { class: "rp-score-val" }, score.toFixed(2))
          )
        )
      )
    );
  });

  return el(
    "section",
    {
      id: "rp-sec-genes",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-genes",
    },
    el("h2", { id: "rp-heading-genes", class: "rp-block-heading" }, "Gene & Target Associations"),
    el(
      "p",
      { class: "rp-block-note" },
      "Open Targets overall association scores (0–1) rank evidence strength rather than disease risk."
    ),
    el(
      "div",
      { class: "rp-table-card" },
      el(
        "table",
        { class: "rp-data-table" },
        el(
          "thead",
          null,
          el(
            "tr",
            null,
            el("th", { scope: "col" }, "Symbol"),
            el("th", { scope: "col" }, "Gene / Target Name"),
            el("th", { scope: "col" }, "Score")
          )
        ),
        tbody
      )
    )
  );
}

function buildKnownDrugsBlock(drugs) {
  if (!Array.isArray(drugs) || drugs.length === 0) return null;
  const sorted = [...drugs].sort((a, b) => (b.max_phase ?? -1) - (a.max_phase ?? -1));

  const tbody = el("tbody");
  sorted.forEach((d) => {
    const href = safeUrl(d.url);
    const phaseNum = Number(d.max_phase);
    const phaseCls =
      phaseNum >= 4 ? "is-phase-4" : phaseNum >= 3 ? "is-phase-3" : phaseNum >= 2 ? "is-phase-2" : "is-phase-1";
    const mechText = [d.mechanism, d.target ? `Target: ${d.target}` : ""].filter(Boolean).join(" · ");
    tbody.appendChild(
      el(
        "tr",
        null,
        el(
          "th",
          { scope: "row" },
          href
            ? el("a", { href, target: "_blank", rel: "noopener noreferrer" }, d.name)
            : d.name
        ),
        el("td", null, d.drug_type || "—"),
        el("td", null, mechText || "—"),
        el(
          "td",
          null,
          el("span", { class: `rp-phase-pill ${phaseCls}` }, formatPhase(d.max_phase))
        )
      )
    );
  });

  return el(
    "section",
    {
      id: "rp-sec-drugs",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-drugs",
    },
    el("h2", { id: "rp-heading-drugs", class: "rp-block-heading" }, "Known Drugs"),
    el(
      "div",
      { class: "rp-table-card" },
      el(
        "table",
        { class: "rp-data-table" },
        el(
          "thead",
          null,
          el(
            "tr",
            null,
            el("th", { scope: "col" }, "Drug"),
            el("th", { scope: "col" }, "Type"),
            el("th", { scope: "col" }, "Mechanism"),
            el("th", { scope: "col" }, "Max Phase")
          )
        ),
        tbody
      )
    )
  );
}

function buildAdverseEventsBlock(events) {
  if (!Array.isArray(events) || events.length === 0) return null;
  const sorted = [...events].sort((a, b) => (b.count || 0) - (a.count || 0));
  const maxCount = Math.max(1, sorted[0]?.count || 1);

  const list = el("ul", { class: "rp-ae-list" });
  sorted.forEach((ae) => {
    const pct = Math.max(2, Math.round(((ae.count || 0) / maxCount) * 100));
    list.appendChild(
      el(
        "li",
        { class: "rp-ae-item" },
        el("span", { class: "rp-ae-term" }, ae.term),
        el(
          "div",
          { class: "rp-ae-bar-track", "aria-hidden": "true" },
          el("div", { class: "rp-ae-bar-fill", style: { width: `${pct}%` } })
        ),
        el("span", { class: "rp-ae-count" }, fmtNumber(ae.count))
      )
    );
  });

  return el(
    "section",
    {
      id: "rp-sec-adverse",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-adverse",
    },
    el("h2", { id: "rp-heading-adverse", class: "rp-block-heading" }, "Adverse-Event Reports (FAERS)"),
    el(
      "div",
      { class: "rp-callout rp-callout-warn" },
      el("strong", null, "FAERS Caveat: "),
      "Counts represent spontaneous reports submitted to the FDA Adverse Event Reporting System. They do not measure incidence or risk, and a report does not establish that the product caused the event."
    ),
    el("div", { class: "rp-card" }, list)
  );
}

function buildTrialsBlock(trials, { embedded = false } = {}) {
  if (!Array.isArray(trials) || trials.length === 0) return null;

  let statusFilter = "all";
  let phaseFilter = "all";
  let sortCol = "status";
  let sortDir = 1;

  const statuses = Array.from(new Set(trials.map((t) => t.status || "UNKNOWN"))).sort();
  const phases = Array.from(
    new Set(trials.flatMap((t) => (Array.isArray(t.phases) && t.phases.length ? t.phases : ["Not specified"])))
  ).sort();

  const statusSelect = el(
    "select",
    {
      class: "rp-select",
      "aria-label": "Filter trials by status",
      onchange: () => {
        statusFilter = statusSelect.value;
        renderRows();
      },
    },
    el("option", { value: "all" }, `All statuses (${trials.length})`),
    ...statuses.map((st) => el("option", { value: st }, humanStatus(st)))
  );

  const phaseSelect = el(
    "select",
    {
      class: "rp-select",
      "aria-label": "Filter trials by phase",
      onchange: () => {
        phaseFilter = phaseSelect.value;
        renderRows();
      },
    },
    el("option", { value: "all" }, "All phases"),
    ...phases.map((ph) => el("option", { value: ph }, ph))
  );

  const countLabel = el("span", { class: "rp-filter-count" });

  function makeSortTh(col, label) {
    return el(
      "th",
      { scope: "col" },
      el(
        "button",
        {
          type: "button",
          class: "rp-sort-th-btn",
          onclick: () => {
            if (sortCol === col) sortDir = -sortDir;
            else {
              sortCol = col;
              sortDir = 1;
            }
            renderRows();
          },
        },
        label
      )
    );
  }

  const tbody = el("tbody");
  const mobileCards = el("div", { class: "rp-trials-cards" });

  function renderRows() {
    const filtered = trials.filter((t) => {
      if (statusFilter !== "all" && (t.status || "UNKNOWN") !== statusFilter) return false;
      if (phaseFilter !== "all") {
        const tPhases = Array.isArray(t.phases) && t.phases.length ? t.phases : ["Not specified"];
        if (!tPhases.includes(phaseFilter)) return false;
      }
      return true;
    });

    filtered.sort((a, b) => {
      const av =
        sortCol === "nct"
          ? a.nct_id || ""
          : sortCol === "title"
            ? a.title || ""
            : sortCol === "phase"
              ? (a.phases || []).join(", ")
              : humanStatus(a.status);
      const bv =
        sortCol === "nct"
          ? b.nct_id || ""
          : sortCol === "title"
            ? b.title || ""
            : sortCol === "phase"
              ? (b.phases || []).join(", ")
              : humanStatus(b.status);
      return av.localeCompare(bv) * sortDir;
    });

    countLabel.textContent = `Showing ${filtered.length} of ${trials.length} trials`;
    tbody.textContent = "";
    mobileCards.textContent = "";

    if (filtered.length === 0) {
      tbody.appendChild(
        el("tr", null, el("td", { colspan: "5", class: "rp-empty-cell" }, "No trials match these filters."))
      );
      mobileCards.appendChild(el("p", { class: "rp-empty-note" }, "No trials match these filters."));
      return;
    }

    filtered.forEach((t) => {
      const href = safeUrl(t.url);
      const stLabel = humanStatus(t.status);
      const stKey = String(t.status || "UNKNOWN").toUpperCase();
      const stCls =
        stKey === "RECRUITING"
          ? "is-recruiting"
          : stKey === "COMPLETED"
            ? "is-completed"
            : stKey === "TERMINATED" || stKey === "WITHDRAWN"
              ? "is-stopped"
              : "is-neutral";
      const phaseText = Array.isArray(t.phases) && t.phases.length ? t.phases.join(", ") : "—";
      const intervText = Array.isArray(t.interventions) && t.interventions.length ? t.interventions.slice(0, 3).join(", ") : "—";

      const nctNode = href
        ? el("a", { href, target: "_blank", rel: "noopener noreferrer", class: "rp-mono-link" }, t.nct_id)
        : el("span", { class: "rp-mono-link" }, t.nct_id);

      tbody.appendChild(
        el(
          "tr",
          null,
          el("th", { scope: "row" }, nctNode),
          el("td", { class: "rp-trial-title-cell" }, t.title || ""),
          el("td", null, el("span", { class: `rp-status-pill ${stCls}` }, stLabel)),
          el("td", null, phaseText),
          el("td", { class: "rp-trial-interv-cell" }, intervText)
        )
      );

      mobileCards.appendChild(
        el(
          "article",
          { class: "rp-trial-card" },
          el(
            "div",
            { class: "rp-trial-card-top" },
            href
              ? el("a", { href, target: "_blank", rel: "noopener noreferrer", class: "rp-mono-link" }, t.nct_id)
              : el("span", { class: "rp-mono-link" }, t.nct_id),
            el("span", { class: `rp-status-pill ${stCls}` }, stLabel)
          ),
          el("h3", { class: "rp-trial-card-title" }, t.title || ""),
          el(
            "div",
            { class: "rp-trial-card-meta" },
            el("span", null, `Phase: ${phaseText}`),
            intervText !== "—" ? el("span", null, `Interventions: ${intervText}`) : null
          )
        )
      );
    });
  }

  renderRows();

  const controlsAndTable = [
    el("div", { class: "rp-sub-toolbar" }, statusSelect, phaseSelect, countLabel),
    el(
      "div",
      { class: "rp-table-card rp-trials-table-wrap" },
      el(
        "table",
        { class: "rp-data-table" },
        el(
          "thead",
          null,
          el(
            "tr",
            null,
            makeSortTh("nct", "NCT ID"),
            makeSortTh("title", "Study Title"),
            makeSortTh("status", "Status"),
            makeSortTh("phase", "Phase"),
            el("th", { scope: "col" }, "Interventions")
          )
        ),
        tbody
      )
    ),
    mobileCards,
  ];

  if (embedded) {
    return el(
      "div",
      { class: "rp-trials-embedded" },
      el("h3", { class: "rp-subsection-heading" }, "Trials Table"),
      ...controlsAndTable
    );
  }

  return el(
    "section",
    {
      id: "rp-sec-trials",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-trials",
    },
    el("h2", { id: "rp-heading-trials", class: "rp-block-heading" }, "Trials Table"),
    ...controlsAndTable
  );
}

function buildGalleryBlock(report, mode, slug, lightbox, allReportImages) {
  const galleryImgs = (report.images || []).filter((img) => img.role === "gallery" && img.filename);
  if (galleryImgs.length === 0) return null;

  const grid = el("div", { class: "rp-gallery-grid" });
  galleryImgs.forEach((img) => {
    const globalIdx = allReportImages.push(img) - 1;
    const credit = [img.credit, img.license].filter(Boolean).join(" · ");
    const fig = el(
      "figure",
      {
        class: "rp-gallery-item",
        tabindex: "0",
        role: "button",
        "aria-label": `Open image: ${img.title || img.caption || "Gallery image"}`,
      },
      el(
        "div",
        { class: "rp-gallery-btn" },
        el("img", {
          src: api.imageUrl(mode, slug, img.filename),
          alt: img.caption || img.title || "Report visual",
          loading: "lazy",
          class: "rp-gallery-img",
        })
      ),
      el(
        "figcaption",
        { class: "rp-gallery-cap" },
        img.title ? el("div", { class: "rp-gallery-title" }, img.title) : null,
        credit ? el("div", { class: "rp-gallery-credit" }, credit) : null
      )
    );
    fig.addEventListener("click", (e) => {
      if (e.target instanceof Element && e.target.closest("a")) return;
      lightbox.open(allReportImages, globalIdx, fig);
    });
    fig.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        if (e.target instanceof Element && e.target.closest("a")) return;
        e.preventDefault();
        lightbox.open(allReportImages, globalIdx, fig);
      }
    });
    grid.appendChild(fig);
  });

  return el(
    "section",
    {
      id: "rp-sec-gallery",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-gallery",
    },
    el("h2", { id: "rp-heading-gallery", class: "rp-block-heading" }, "Visual Gallery"),
    grid
  );
}

function buildReferencesBlock(report, orderedIds, sourceNumMap) {
  if (orderedIds.length === 0) return null;
  const sources = report.sources || {};
  const kindsPresent = Array.from(new Set(orderedIds.map((id) => sources[id]?.kind).filter(Boolean)));
  const studyTypesPresent = Array.from(
    new Set(
      orderedIds
        .map((id) => {
          const st = sources[id]?.study_type;
          return st ? String(st).trim().toLowerCase() : "";
        })
        .filter(Boolean)
    )
  ).sort((a, b) => {
    const ia = STUDY_TYPE_ORDER.indexOf(a);
    const ib = STUDY_TYPE_ORDER.indexOf(b);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });

  let kindFilter = "all";
  let studyTypeFilter = "all";
  let sortMode = "default";
  let query = "";

  const searchInput = el("input", {
    type: "search",
    class: "rp-search-input",
    placeholder: "Search references by title, author, journal, ID…",
    "aria-label": "Search references",
    oninput: () => {
      query = searchInput.value.trim().toLowerCase();
      renderList();
    },
  });

  const sortSelect = el(
    "select",
    {
      class: "rp-select",
      "aria-label": "Sort references",
      onchange: () => {
        sortMode = sortSelect.value;
        renderList();
      },
    },
    el("option", { value: "default" }, "Sort: Default"),
    el("option", { value: "cited" }, "Sort: Most cited"),
    el("option", { value: "newest" }, "Sort: Newest")
  );

  const countSpan = el("span", { class: "rp-filter-count" });
  const kindRow = el("div", { class: "rp-pill-row", role: "group", "aria-label": "Filter references by source database" });
  const kindBtns = [];

  if (kindsPresent.length > 1) {
    [{ k: "all", label: `All (${orderedIds.length})` }, ...kindsPresent.map((k) => ({ k, label: humanSourceKind(k) }))].forEach(
      (item) => {
        const btn = el(
          "button",
          {
            type: "button",
            class: `rp-pill${item.k === "all" ? " is-active" : ""}`,
            "aria-pressed": String(item.k === "all"),
            dataset: { kind: item.k },
            onclick: () => {
              kindFilter = item.k;
              kindBtns.forEach((b) => {
                const on = b.dataset.kind === kindFilter;
                b.classList.toggle("is-active", on);
                b.setAttribute("aria-pressed", String(on));
              });
              renderList();
            },
          },
          item.label
        );
        kindBtns.push(btn);
        kindRow.appendChild(btn);
      }
    );
  }

  const studyTypeRow = el("div", { class: "rp-pill-row", role: "group", "aria-label": "Filter references by study type" });
  const studyTypeBtns = [];
  if (studyTypesPresent.length > 0) {
    [
      { k: "all", label: "All study types" },
      ...studyTypesPresent.map((k) => ({ k, label: humanStudyType(k) })),
    ].forEach((item) => {
      const btn = el(
        "button",
        {
          type: "button",
          class: `rp-pill${item.k === "all" ? " is-active" : ""}`,
          "aria-pressed": String(item.k === "all"),
          dataset: { stype: item.k },
          onclick: () => {
            studyTypeFilter = item.k;
            studyTypeBtns.forEach((b) => {
              const on = b.dataset.stype === studyTypeFilter;
              b.classList.toggle("is-active", on);
              b.setAttribute("aria-pressed", String(on));
            });
            renderList();
          },
        },
        item.label
      );
      studyTypeBtns.push(btn);
      studyTypeRow.appendChild(btn);
    });
  }

  const ol = el("ol", { class: "rp-ref-list" });

  function renderList() {
    ol.textContent = "";
    let matched = orderedIds.filter((id) => {
      const s = sources[id];
      if (!s) return false;
      if (kindFilter !== "all" && s.kind !== kindFilter) return false;
      if (studyTypeFilter !== "all") {
        const st = s.study_type ? String(s.study_type).trim().toLowerCase() : "";
        if (st !== studyTypeFilter) return false;
      }
      if (query) {
        const hay = `${s.id} ${s.title || ""} ${(s.authors || []).join(" ")} ${s.journal || ""} ${s.year || ""} ${s.study_type || ""}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    if (sortMode === "cited") {
      matched = [...matched].sort((a, b) => {
        const ca = typeof sources[a]?.cited_by === "number" ? sources[a].cited_by : -1;
        const cb = typeof sources[b]?.cited_by === "number" ? sources[b].cited_by : -1;
        if (cb !== ca) return cb - ca;
        return (sourceNumMap.get(a) || 0) - (sourceNumMap.get(b) || 0);
      });
    } else if (sortMode === "newest") {
      matched = [...matched].sort((a, b) => {
        const ya = Number(sources[a]?.year) || 0;
        const yb = Number(sources[b]?.year) || 0;
        if (yb !== ya) return yb - ya;
        return (sourceNumMap.get(a) || 0) - (sourceNumMap.get(b) || 0);
      });
    }

    countSpan.textContent = `Showing ${matched.length} of ${orderedIds.length} references`;

    if (matched.length === 0) {
      ol.appendChild(el("li", { class: "rp-empty-note" }, "No references match your filter."));
      return;
    }

    matched.forEach((id) => {
      const s = sources[id];
      const num = sourceNumMap.get(id);
      const href = safeUrl(s.url);
      const authors = formatAuthors(s.authors);
      const venue = [s.journal, s.year ? String(s.year) : ""].filter(Boolean).join(" · ");

      ol.appendChild(
        el(
          "li",
          { class: "rp-ref-item", id: `rp-ref-${num}` },
          el("span", { class: "rp-ref-num" }, `[${num}]`),
          el(
            "div",
            { class: "rp-ref-body" },
            el(
              "div",
              { class: "rp-ref-title-row" },
              href
                ? el("a", { href, target: "_blank", rel: "noopener noreferrer", class: "rp-ref-title" }, s.title || s.id)
                : el("span", { class: "rp-ref-title" }, s.title || s.id)
            ),
            el(
              "div",
              { class: "rp-ref-meta" },
              el("span", { class: "rp-badge rp-badge-kind" }, humanSourceKind(s.kind)),
              s.study_type ? el("span", { class: "rp-badge rp-badge-study-type" }, humanStudyType(s.study_type)) : null,
              authors ? el("span", null, authors) : null,
              venue ? el("span", null, venue) : null,
              s.is_preprint ? el("span", { class: "rp-badge rp-badge-warn" }, "Preprint") : null,
              s.open_access ? el("span", { class: "rp-badge rp-badge-ok" }, "Open access") : null,
              typeof s.cited_by === "number" && s.cited_by > 0
                ? el("span", { class: "rp-badge" }, `Cited by ${fmtNumber(s.cited_by)}`)
                : null
            )
          )
        )
      );
    });
  }

  renderList();

  return el(
    "section",
    {
      id: "rp-sec-references",
      class: "rp-block rp-reveal",
      "aria-labelledby": "rp-heading-references",
    },
    el("h2", { id: "rp-heading-references", class: "rp-block-heading" }, "References"),
    el("div", { class: "rp-sub-toolbar" }, searchInput, sortSelect, countSpan),
    kindsPresent.length > 1 ? kindRow : null,
    studyTypesPresent.length > 0 ? studyTypeRow : null,
    ol
  );
}

function buildFooter(report) {
  const stats = report.stats || {};
  const statItems = [
    { label: "Sections", val: `${stats.sections_ok ?? 0}/${stats.sections_total ?? (report.sections || []).length}` },
    { label: "Sources", val: fmtNumber(stats.sources_count ?? Object.keys(report.sources || {}).length) },
    { label: "Findings", val: fmtNumber(stats.findings_count ?? 0) },
    { label: "Trials", val: fmtNumber(stats.trials_count ?? (report.trials || []).length) },
  ];
  if (typeof stats.elapsed_seconds === "number" && stats.elapsed_seconds > 0) {
    statItems.push({ label: "Generated in", val: `${stats.elapsed_seconds.toFixed(1)}s` });
  }

  const disclaimerParas = String(report.disclaimer || "")
    .split(/\n\s*\n/)
    .map((p) => p.trim())
    .filter(Boolean);

  return el(
    "footer",
    { class: "rp-footer rp-reveal" },
    el(
      "div",
      { class: "rp-stats-bar" },
      ...statItems.map((it) =>
        el(
          "div",
          { class: "rp-stat-chip" },
          el("span", { class: "rp-stat-label" }, it.label),
          el("strong", { class: "rp-stat-val" }, it.val)
        )
      )
    ),
    disclaimerParas.length > 0
      ? el(
          "div",
          { class: "rp-disclaimer" },
          el("h3", { class: "rp-disclaimer-title" }, "Disclaimer"),
          ...disclaimerParas.map((p) => el("p", null, p))
        )
      : null
  );
}

/**
 * Mount the interactive report screen into `container`.
 * @param {HTMLElement} container
 * @param {{ mode: string, slug: string }} params
 * @returns {Promise<() => void>} cleanup function
 */
export async function mountReport(container, { mode, slug }) {
  const cleanups = [];
  let unmounted = false;

  container.textContent = "";
  const loadingView = el(
    "div",
    { class: "rp-loading-state", role: "status", "aria-live": "polite" },
    el("div", { class: "rp-spinner", "aria-hidden": "true" }),
    el("p", null, "Loading report…")
  );
  container.appendChild(loadingView);

  let report;
  try {
    report = await api.report(mode, slug);
  } catch (err) {
    if (unmounted) return () => {};
    container.textContent = "";
    container.appendChild(
      el(
        "div",
        { class: "rp-error-state", role: "alert" },
        el("h2", null, "Could not load report"),
        el("p", null, err?.message || "An unexpected error occurred."),
        el("a", { href: "#/", class: "rp-btn-secondary" }, "← Back to reports")
      )
    );
    return () => {
      unmounted = true;
    };
  }

  if (unmounted) return () => {};
  container.textContent = "";

  if (report?.topic) {
    document.title = `${report.topic} — AIMS`;
  }

  const orderedIds = orderedSourceIds(report);
  const sourceNumMap = new Map();
  orderedIds.forEach((sid, idx) => sourceNumMap.set(sid, idx + 1));

  const citePop = createCitationPopover(report, sourceNumMap);
  cleanups.push(() => citePop.destroy());

  const lightbox = createLightbox(mode, slug);
  cleanups.push(() => lightbox.destroy());

  const chat = createChat({
    mode,
    slug,
    getReport: () => report,
    onCitationClick: (sourceId, anchorEl) => citePop.open(sourceId, anchorEl, true),
  });
  document.body.appendChild(chat.element);
  cleanups.push(() => chat.destroy());

  // Reading progress bar at top of viewport
  const progressBar = el("div", { class: "rp-progress-bar", "aria-hidden": "true" });
  const progressFill = el("div", { class: "rp-progress-fill" });
  progressBar.appendChild(progressFill);

  function updateProgress() {
    const docEl = document.documentElement;
    const scrollTop = window.scrollY || docEl.scrollTop || 0;
    const maxScroll = Math.max(1, docEl.scrollHeight - window.innerHeight);
    const pct = Math.max(0, Math.min(100, (scrollTop / maxScroll) * 100));
    progressFill.style.transform = `scaleX(${pct / 100})`;
  }
  window.addEventListener("scroll", updateProgress, { passive: true });
  window.addEventListener("resize", updateProgress, { passive: true });
  cleanups.push(() => {
    window.removeEventListener("scroll", updateProgress);
    window.removeEventListener("resize", updateProgress);
  });

  // Hero
  const heroObj = buildHero(report, mode, slug, () => chat.open());
  cleanups.push(() => heroObj.cleanup());

  // Main layout: left sticky nav + article body
  const navList = el("ul", { class: "rp-toc-list" });
  const navAside = el(
    "nav",
    { class: "rp-toc", "aria-label": "Report sections" },
    el("div", { class: "rp-toc-heading" }, "Contents"),
    navList
  );
  const article = el("div", { class: "rp-article" });

  const navTargets = [];
  function registerNav(id, label, count = null) {
    const link = el(
      "a",
      {
        href: `#${id}`,
        class: "rp-toc-link",
        onclick: (e) => {
          e.preventDefault();
          const target = document.getElementById(id);
          if (target) {
            target.scrollIntoView({
              behavior: prefersReducedMotion() ? "auto" : "smooth",
              block: "start",
            });
          }
        },
      },
      el("span", { class: "rp-toc-label" }, label),
      count !== null && count > 0 ? el("span", { class: "rp-toc-count" }, String(count)) : null
    );
    navList.appendChild(el("li", { class: "rp-toc-item" }, link));
    navTargets.push({ id, link });
  }

  // 2. Insights
  const insightsEl = buildInsightsBlock(report, citePop);
  article.appendChild(insightsEl);
  registerNav("rp-sec-insights", "Insights");

  // 3. At a Glance
  const glanceEl = buildAtAGlanceBlock(report, cleanups);
  if (glanceEl) {
    article.appendChild(glanceEl);
    registerNav("rp-sec-glance", "At a Glance");
  }

  // 4. In Plain Language (right after At a Glance)
  const plainEl = buildPlainLanguageBlock(report.patient_resources);
  if (plainEl) {
    article.appendChild(plainEl);
    registerNav("rp-sec-plain", "In Plain Language", report.patient_resources.length);
  }

  // 5. Sections + global findings filter toolbar
  const sections = Array.isArray(report.sections) ? report.sections : [];
  const allFindings = sections.flatMap((s) => s.findings || []);
  const allCategories = Array.from(
    new Set(allFindings.map((f) => (f.category || "").trim().toLowerCase()).filter(Boolean))
  ).sort();

  const filterState = {
    evidence: "all",
    category: "all",
    sort: "default",
    query: "",
  };

  const sectionRenderers = [];
  const matchCountEl = el("span", { class: "rp-filter-count" });
  const clearFiltersBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-ghost-sm",
      hidden: true,
      onclick: () => {
        filterState.evidence = "all";
        filterState.category = "all";
        filterState.sort = "default";
        filterState.query = "";
        searchFindingsInput.value = "";
        sortSelect.value = "default";
        updateFilterButtons();
        applyFindingsFilter();
      },
    },
    "Clear filters"
  );

  const searchFindingsInput = el("input", {
    type: "search",
    class: "rp-search-input",
    placeholder: "Search findings across report…",
    "aria-label": "Search findings across report",
    oninput: () => {
      filterState.query = searchFindingsInput.value.trim().toLowerCase();
      applyFindingsFilter();
    },
  });

  const sortSelect = el(
    "select",
    {
      class: "rp-select",
      "aria-label": "Sort findings",
      onchange: () => {
        filterState.sort = sortSelect.value;
        applyFindingsFilter();
      },
    },
    el("option", { value: "default" }, "Sort: Default order"),
    el("option", { value: "evidence" }, "Sort: Evidence strength")
  );

  const evFilterBtns = [];
  const evRow = el("div", { class: "rp-pill-row", role: "group", "aria-label": "Filter by evidence strength" });
  [
    { key: "all", label: "All evidence" },
    { key: "established", label: "Established" },
    { key: "emerging", label: "Emerging" },
    { key: "speculative", label: "Speculative" },
    { key: "insufficient", label: "Insufficient" },
  ].forEach((opt) => {
    const btn = el(
      "button",
      {
        type: "button",
        class: `rp-pill rp-ev-pill${opt.key !== "all" ? ` is-${opt.key}` : ""}${opt.key === "all" ? " is-active" : ""}`,
        "aria-pressed": String(opt.key === "all"),
        dataset: { ev: opt.key },
        onclick: () => {
          filterState.evidence = opt.key;
          updateFilterButtons();
          applyFindingsFilter();
        },
      },
      opt.label
    );
    evFilterBtns.push(btn);
    evRow.appendChild(btn);
  });

  const catFilterBtns = [];
  let catRow = null;
  if (allCategories.length > 0) {
    catRow = el("div", { class: "rp-pill-row", role: "group", "aria-label": "Filter by category" });
    [{ key: "all", label: "All categories" }, ...allCategories.map((c) => ({ key: c, label: humanCategory(c) }))].forEach(
      (opt) => {
        const btn = el(
          "button",
          {
            type: "button",
            class: `rp-pill${opt.key === "all" ? " is-active" : ""}`,
            "aria-pressed": String(opt.key === "all"),
            dataset: { cat: opt.key },
            onclick: () => {
              filterState.category = opt.key;
              updateFilterButtons();
              applyFindingsFilter();
            },
          },
          opt.label
        );
        catFilterBtns.push(btn);
        catRow.appendChild(btn);
      }
    );
  }

  function updateFilterButtons() {
    evFilterBtns.forEach((b) => {
      const on = b.dataset.ev === filterState.evidence;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    catFilterBtns.forEach((b) => {
      const on = b.dataset.cat === filterState.category;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-pressed", String(on));
    });
  }

  if (allFindings.length > 0) {
    const toolbar = el(
      "div",
      { class: "rp-findings-toolbar", role: "region", "aria-label": "Filter and search findings" },
      el("div", { class: "rp-toolbar-top" }, searchFindingsInput, sortSelect, matchCountEl, clearFiltersBtn),
      evRow,
      catRow
    );
    article.appendChild(toolbar);
  }

  function applyFindingsFilter() {
    let totalShown = 0;
    const isFiltered =
      filterState.evidence !== "all" ||
      filterState.category !== "all" ||
      filterState.query !== "" ||
      filterState.sort !== "default";

    sectionRenderers.forEach((fn) => {
      totalShown += fn();
    });

    if (allFindings.length > 0) {
      matchCountEl.textContent = isFiltered
        ? `${totalShown} of ${allFindings.length} findings`
        : `${allFindings.length} findings`;
      clearFiltersBtn.hidden = !isFiltered;
    }
  }

  // Render each report section
  const allReportImages = [];
  const sourcesMap = report.sources || {};
  let trialsEmbedded = false;
  sections.forEach((sec) => {
    const secId = `rp-sec-${sec.key}`;
    const secFindings = Array.isArray(sec.findings) ? sec.findings : [];
    const secCharts = (report.charts || []).filter((c) => c.section_key === sec.key);
    const secImages = (report.images || []).filter(
      (img) => img.role === "inline" && img.section_key === sec.key && img.filename
    );

    const statusMessages = {
      evidence_only:
        "AI synthesis was not run for this section. The retrieved database records are listed below.",
      error: sec.error
        ? `Synthesis error: ${sec.error}`
        : "An error occurred while synthesizing this section.",
      refused:
        sec.error || "The AI provider declined to synthesize this section. Underlying sources remain available.",
    };

    const statusEl =
      sec.status && sec.status !== "ok"
        ? el(
            "div",
            { class: `rp-callout ${sec.status === "evidence_only" ? "rp-callout-info" : "rp-callout-warn"}` },
            statusMessages[sec.status] || sec.error || `Section status: ${sec.status}`
          )
        : null;

    const sectionEl = el(
      "section",
      {
        id: secId,
        class: "rp-section rp-reveal",
        "aria-labelledby": `${secId}-title`,
      },
      el(
        "div",
        { class: "rp-section-head" },
        el("h2", { id: `${secId}-title`, class: "rp-section-title" }, sec.title || sec.key),
        sec.description ? el("p", { class: "rp-section-desc" }, sec.description) : null
      ),
      sec.summary ? el("p", { class: "rp-section-summary" }, sec.summary) : null,
      statusEl
    );

    if (secCharts.length > 0) {
      const chartGrid = el("div", {
        class: `rp-charts-grid${secCharts.length === 1 ? " is-single" : ""}`,
      });
      sectionEl.appendChild(chartGrid);
      secCharts.forEach((ch) => cleanups.push(renderChart(chartGrid, ch)));
    }

    if (secImages.length > 0) {
      const figWrap = el("div", { class: "rp-inline-figures" });
      secImages.forEach((img) => {
        const globalIdx = allReportImages.push(img) - 1;
        const creditParts = [img.credit, img.license].filter(Boolean).join(" · ");
        const srcHref = safeUrl(img.source_url);
        const fig = el(
          "figure",
          {
            class: "rp-inline-figure",
            tabindex: "0",
            role: "button",
            "aria-label": `Expand figure: ${img.title || img.caption || "Image"}`,
          },
          el(
            "div",
            { class: "rp-inline-img-btn" },
            el("img", {
              src: api.imageUrl(mode, slug, img.filename),
              alt: img.caption || img.title || sec.title,
              loading: "lazy",
              class: "rp-inline-img",
            })
          ),
          el(
            "figcaption",
            { class: "rp-inline-caption" },
            img.caption || img.title ? el("span", { class: "rp-inline-cap-text" }, img.caption || img.title) : null,
            creditParts || srcHref
              ? el(
                  "span",
                  { class: "rp-inline-cap-credit" },
                  srcHref
                    ? el("a", { href: srcHref, target: "_blank", rel: "noopener noreferrer" }, creditParts || "Source")
                    : creditParts
                )
              : null
          )
        );
        fig.addEventListener("click", (e) => {
          if (e.target instanceof Element && e.target.closest("a")) return;
          lightbox.open(allReportImages, globalIdx, fig);
        });
        fig.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            if (e.target instanceof Element && e.target.closest("a")) return;
            e.preventDefault();
            lightbox.open(allReportImages, globalIdx, fig);
          }
        });
        figWrap.appendChild(fig);
      });
      sectionEl.appendChild(figWrap);
    }

    if (secFindings.length > 0) {
      const findingsList = el("div", { class: "rp-findings-list" });
      sectionEl.appendChild(findingsList);

      const renderSectionFindings = () => {
        findingsList.textContent = "";
        let list = secFindings.filter((f) => {
          if (filterState.evidence !== "all" && f.evidence_level !== filterState.evidence) return false;
          if (filterState.category !== "all" && (f.category || "").trim().toLowerCase() !== filterState.category) {
            return false;
          }
          if (filterState.query) {
            const hay = `${f.title || ""} ${f.summary || ""} ${(f.details || []).join(" ")} ${f.category || ""}`.toLowerCase();
            if (!hay.includes(filterState.query)) return false;
          }
          return true;
        });

        if (filterState.sort === "evidence") {
          list = [...list].sort(
            (a, b) => (EVIDENCE_ORDER[a.evidence_level] ?? 9) - (EVIDENCE_ORDER[b.evidence_level] ?? 9)
          );
        }

        if (list.length === 0) {
          findingsList.appendChild(
            el("p", { class: "rp-empty-note" }, "No findings in this section match the active filters.")
          );
          return 0;
        }

        list.forEach((f) => {
          const ev = EVIDENCE_META[f.evidence_level] || EVIDENCE_META.emerging;
          const details = Array.isArray(f.details) ? f.details : [];
          const cites = Array.isArray(f.source_ids) ? f.source_ids : [];

          let detailsBlock = null;
          if (details.length > 0) {
            detailsBlock = el(
              "details",
              { class: "rp-finding-details" },
              el(
                "summary",
                { class: "rp-finding-details-toggle" },
                `${details.length} supporting ${details.length === 1 ? "detail" : "details"}`
              ),
              el("ul", { class: "rp-finding-details-list" }, ...details.map((d) => el("li", null, d)))
            );
          }

          const studyTypeSummary = summarizeFindingStudyTypes(cites, sourcesMap);

          findingsList.appendChild(
            el(
              "article",
              { class: `rp-finding-card ${ev.cls}` },
              el(
                "div",
                { class: "rp-finding-badges" },
                el("span", { class: `rp-ev-badge ${ev.cls}` }, ev.label),
                ...studyTypeSummary.map(([stKey, cnt]) =>
                  el("span", { class: "rp-badge rp-badge-study-type" }, `${cnt} ${humanStudyType(stKey)}`)
                ),
                f.category ? el("span", { class: "rp-cat-chip" }, humanCategory(f.category)) : null,
                f.unverified
                  ? el("span", { class: "rp-badge rp-badge-warn" }, "Unverified")
                  : null
              ),
              el("h3", { class: "rp-finding-title" }, f.title || ""),
              el("p", { class: "rp-finding-summary" }, f.summary || ""),
              detailsBlock,
              cites.length > 0
                ? el("div", { class: "rp-cite-row" }, ...cites.map((sid) => citePop.makeChip(sid)))
                : null
            )
          );
        });

        return list.length;
      };

      sectionRenderers.push(renderSectionFindings);
    } else if (Array.isArray(sec.source_ids) && sec.source_ids.length > 0) {
      // Evidence-only compact reference cards
      const refGrid = el("div", { class: "rp-compact-refs" });
      sec.source_ids.forEach((sid) => {
        const s = sourcesMap[sid];
        if (!s) return;
        const num = sourceNumMap.get(sid);
        const href = safeUrl(s.url);
        const venue = [s.journal, s.year ? String(s.year) : ""].filter(Boolean).join(" · ");
        refGrid.appendChild(
          el(
            "article",
            { class: "rp-compact-ref-card" },
            el(
              "div",
              { class: "rp-compact-ref-top" },
              num ? el("span", { class: "rp-ref-num" }, `[${num}]`) : null,
              el("span", { class: "rp-badge rp-badge-kind" }, humanSourceKind(s.kind)),
              venue ? el("span", { class: "rp-compact-ref-venue" }, venue) : null
            ),
            el(
              "h3",
              { class: "rp-compact-ref-title" },
              href
                ? el("a", { href, target: "_blank", rel: "noopener noreferrer" }, s.title || s.id)
                : s.title || s.id
            ),
            s.snippet
              ? el(
                  "p",
                  { class: "rp-compact-ref-snippet" },
                  s.snippet.length > 180 ? `${s.snippet.slice(0, 177).trimEnd()}…` : s.snippet
                )
              : null
          )
        );
      });
      sectionEl.appendChild(refGrid);
    }

    const isTrialsSection =
      !trialsEmbedded &&
      (sec.key === "clinical_trials" || (sec.title || "").trim().toLowerCase() === "clinical trials");
    if (isTrialsSection && Array.isArray(report.trials) && report.trials.length > 0) {
      const embeddedTrials = buildTrialsBlock(report.trials, { embedded: true });
      if (embeddedTrials) {
        sectionEl.appendChild(embeddedTrials);
        trialsEmbedded = true;
      }
    }

    article.appendChild(sectionEl);
    registerNav(secId, sec.title || sec.key, secFindings.length);
  });

  applyFindingsFilter();

  // 7. Special blocks
  const compoundEl = buildCompoundBlock(report.compound);
  if (compoundEl) {
    article.appendChild(compoundEl);
    registerNav("rp-sec-compound", "Compound Facts");
  }

  const genesEl = buildGenesBlock(report.gene_associations);
  if (genesEl) {
    article.appendChild(genesEl);
    registerNav("rp-sec-genes", "Gene Associations", report.gene_associations.length);
  }

  const drugsEl = buildKnownDrugsBlock(report.known_drugs);
  if (drugsEl) {
    article.appendChild(drugsEl);
    registerNav("rp-sec-drugs", "Known Drugs", report.known_drugs.length);
  }

  const adverseEl = buildAdverseEventsBlock(report.adverse_events);
  if (adverseEl) {
    article.appendChild(adverseEl);
    registerNav("rp-sec-adverse", "Adverse Events", report.adverse_events.length);
  }

  if (!trialsEmbedded) {
    const trialsEl = buildTrialsBlock(report.trials);
    if (trialsEl) {
      article.appendChild(trialsEl);
      registerNav("rp-sec-trials", "Trials Table", report.trials.length);
    }
  }

  const pipelineEl = buildPipelineBlock(report.pipeline_trials);
  if (pipelineEl) {
    article.appendChild(pipelineEl);
    registerNav("rp-sec-pipeline", "Treatment Pipeline", report.pipeline_trials.length);
  }

  const approvalsEl = buildApprovalsBlock(report.approvals);
  if (approvalsEl) {
    article.appendChild(approvalsEl);
    registerNav("rp-sec-approvals", "FDA Approvals", report.approvals.length);
  }

  const fundingEl = buildFundedResearchBlock(report.funded_projects);
  if (fundingEl) {
    article.appendChild(fundingEl);
    registerNav("rp-sec-funding", "Funded Research", report.funded_projects.length);
  }

  const galleryEl = buildGalleryBlock(report, mode, slug, lightbox, allReportImages);
  if (galleryEl) {
    article.appendChild(galleryEl);
    registerNav("rp-sec-gallery", "Gallery");
  }

  const refsEl = buildReferencesBlock(report, orderedIds, sourceNumMap);
  if (refsEl) {
    article.appendChild(refsEl);
    registerNav("rp-sec-references", "References", orderedIds.length);
  }

  article.appendChild(buildFooter(report));

  // Floating "Ask AI about this report" button
  const chatFab = el(
    "button",
    {
      type: "button",
      class: "rp-chat-fab",
      "aria-label": "Ask AI about this report",
      onclick: () => chat.toggle(),
    },
    el("span", { class: "rp-chat-fab-icon", "aria-hidden": "true" }, "✦"),
    el("span", { class: "rp-chat-fab-label" }, "Ask AI about this report")
  );

  const shell = el(
    "div",
    { class: "rp-root" },
    progressBar,
    heroObj.element,
    el("div", { class: "rp-layout" }, navAside, article),
    chatFab
  );

  container.appendChild(shell);
  updateProgress();

  // Scroll-spy for sticky section nav (single source of truth: scroll vs section offsets)
  if (navTargets.length > 0) {
    let activeId = null;
    let spyRaf = 0;

    const getHeaderOffset = () => {
      const topbar = document.querySelector(".topbar, .app-header, header[role='banner']");
      const h = topbar ? topbar.getBoundingClientRect().height : 0;
      return Math.max(88, Math.round(h) + 32);
    };

    const setActive = (id) => {
      if (!id || id === activeId) return;
      activeId = id;
      let activeLink = null;
      navTargets.forEach((t) => {
        const on = t.id === activeId;
        t.link.classList.toggle("is-active", on);
        if (on) {
          t.link.setAttribute("aria-current", "location");
          activeLink = t.link;
        } else {
          t.link.removeAttribute("aria-current");
        }
      });
      if (activeLink && navAside.scrollHeight > navAside.clientHeight) {
        const railRect = navAside.getBoundingClientRect();
        const linkRect = activeLink.getBoundingClientRect();
        if (linkRect.top < railRect.top + 8) {
          navAside.scrollTop -= railRect.top + 8 - linkRect.top;
        } else if (linkRect.bottom > railRect.bottom - 8) {
          navAside.scrollTop += linkRect.bottom - (railRect.bottom - 8);
        }
      }
    };

    const updateScrollSpy = () => {
      spyRaf = 0;
      const docEl = document.documentElement;
      const atBottom = window.scrollY + window.innerHeight >= docEl.scrollHeight - 4;
      if (atBottom) {
        setActive(navTargets[navTargets.length - 1].id);
        return;
      }
      const threshold = getHeaderOffset();
      let chosen = navTargets[0].id;
      for (const t of navTargets) {
        const node = document.getElementById(t.id);
        if (!node) continue;
        if (node.getBoundingClientRect().top <= threshold) {
          chosen = t.id;
        } else {
          break;
        }
      }
      setActive(chosen);
    };

    const scheduleSpy = () => {
      if (!spyRaf) {
        spyRaf = requestAnimationFrame(updateScrollSpy);
      }
    };

    updateScrollSpy();
    window.addEventListener("scroll", scheduleSpy, { passive: true });
    window.addEventListener("resize", scheduleSpy, { passive: true });
    cleanups.push(() => {
      if (spyRaf) cancelAnimationFrame(spyRaf);
      window.removeEventListener("scroll", scheduleSpy);
      window.removeEventListener("resize", scheduleSpy);
    });
  }

  // Reveal-on-scroll motion (visible by default; short one-time entrance only for below-fold items)
  if (!prefersReducedMotion() && typeof IntersectionObserver !== "undefined") {
    const revealNodes = Array.from(shell.querySelectorAll(".rp-reveal"));
    const pendingSet = new Set();

    const revealNode = (node, observer) => {
      if (!pendingSet.has(node)) return;
      pendingSet.delete(node);
      node.classList.remove("rp-reveal-pending");
      if (observer) observer.unobserve(node);
    };

    const revObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting || entry.boundingClientRect.top <= window.innerHeight) {
            revealNode(entry.target, revObserver);
          }
        });
      },
      { rootMargin: "0px 0px -24px 0px", threshold: 0 }
    );

    revealNodes.forEach((node) => {
      const rect = node.getBoundingClientRect();
      if (rect.top >= window.innerHeight) {
        node.classList.add("rp-reveal-pending", "rp-reveal-anim");
        pendingSet.add(node);
        revObserver.observe(node);
      }
    });

    const sweepReveals = () => {
      if (pendingSet.size === 0) return;
      const vh = window.innerHeight;
      for (const node of Array.from(pendingSet)) {
        if (node.getBoundingClientRect().top <= vh) {
          revealNode(node, revObserver);
        }
      }
    };

    window.addEventListener("scroll", sweepReveals, { passive: true });
    window.addEventListener("resize", sweepReveals, { passive: true });
    cleanups.push(() => {
      revObserver.disconnect();
      window.removeEventListener("scroll", sweepReveals);
      window.removeEventListener("resize", sweepReveals);
    });
  }

  // Auto-open chat if ?chat=1 in hash
  if (hasChatQueryInHash()) {
    requestAnimationFrame(() => {
      if (!unmounted) chat.open();
    });
  }

  return () => {
    unmounted = true;
    for (const fn of cleanups) {
      try {
        fn();
      } catch (_e) {
        // Ignore cleanup errors
      }
    }
  };
}
