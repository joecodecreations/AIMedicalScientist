/**
 * Live Run Status screen (#/run/<jobId>) — Research Orbit SVG, Stage Rail,
 * Animated Counters, Section Progress Rows, Live Discoveries Stream, and Activity Log.
 */

import { api } from "./api.js";
import { el, fmtNumber, modeLabel } from "./util.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const SATELLITES = [
  { id: "pubmed", label: "PubMed", angle: -90, color: "#14b8a6" },
  { id: "clinicaltrials", label: "ClinicalTrials.gov", angle: -38, color: "#338ced" },
  { id: "openfda", label: "openFDA", angle: 14, color: "#e76624" },
  { id: "pubchem", label: "PubChem", angle: 66, color: "#00a888" },
  { id: "europepmc", label: "Europe PMC", angle: 118, color: "#9887ef" },
  { id: "opentargets", label: "Open Targets", angle: 170, color: "#e24d8b" },
  { id: "wikipedia", label: "Wikipedia", angle: 222, color: "#d28e05" },
];

const STAGES = [
  { key: "context", label: "Context" },
  { key: "evidence", label: "Evidence" },
  { key: "synthesis", label: "Synthesis" },
  { key: "enrichment", label: "Extra data" },
  { key: "insights", label: "Insights" },
  { key: "finalizing", label: "Finalizing" },
];

const MAX_DISCOVERIES = 60;

function svgEl(tag, attrs = {}) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) {
      node.setAttribute(k, String(v));
    }
  }
  return node;
}

function prefersReducedMotion() {
  return Boolean(
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function safeHttpUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) {
    return null;
  }
  try {
    const u = new URL(raw.trim());
    return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
  } catch (_e) {
    return null;
  }
}

function formatElapsed(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function formatTimeShort(ts) {
  const d = ts ? new Date(ts) : new Date();
  if (Number.isNaN(d.getTime())) {
    return "";
  }
  return d.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function inferSatelliteId(evt) {
  const data = evt.data || {};
  const haystack = `${evt.section_key || ""} ${evt.section_title || ""} ${evt.message || ""} ${data.kind || ""} ${data.title || ""} ${data.detail || ""} ${data.url || ""}`.toLowerCase();

  if (haystack.includes("clinicaltrials") || haystack.includes("nct0") || data.kind === "trial" || haystack.includes("trial")) {
    return "clinicaltrials";
  }
  if (haystack.includes("openfda") || haystack.includes("faers") || haystack.includes("adverse") || haystack.includes("fda")) {
    return "openfda";
  }
  if (haystack.includes("pubchem") || haystack.includes("compound") || haystack.includes("molecule") || haystack.includes("structure")) {
    return "pubchem";
  }
  if (haystack.includes("europepmc") || haystack.includes("europe pmc")) {
    return "europepmc";
  }
  if (haystack.includes("opentargets") || haystack.includes("open targets") || data.kind === "gene" || data.kind === "drug") {
    return "opentargets";
  }
  if (haystack.includes("wikipedia") || haystack.includes("wikimedia") || data.kind === "image" || evt.type === "context_fetched") {
    return "wikipedia";
  }
  if (haystack.includes("pubmed") || haystack.includes("pmid") || data.kind === "paper" || evt.type === "sources_fetched") {
    return "pubmed";
  }
  return SATELLITES[Math.floor(Math.random() * SATELLITES.length)].id;
}

function createDiscoveryIcon(kind) {
  const paths = {
    paper: "M6 2h9l5 5v15H6zM14 2v6h6M9 13h6M9 17h4",
    trial: "M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.7 3h10.6A2 2 0 0 0 19 18l-5-9V3",
    image: "M3 5h18v14H3zM8.5 10a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3zM21 15l-5-5L5 19",
    gene: "M6 3c0 6 12 6 12 12M18 3c0 6-12 6-12 12M7 6h10M7 18h10M9 12h6",
    drug: "M10.5 20.5 3.5 13.5a4.95 4.95 0 1 1 7-7l7 7a4.95 4.95 0 1 1-7 7zM8.5 8.5l7 7",
    finding: "M12 2l2.4 7.4H22l-6.2 4.5 2.4 7.4L12 16.8l-6.2 4.5 2.4-7.4L2 9.4h7.6z",
    number: "M4 19h16M7 16V9M12 16V5M17 16v-4",
    summary: "M4 6h16M4 12h16M4 18h10",
  };
  const svg = svgEl("svg", {
    viewBox: "0 0 24 24",
    width: "16",
    height: "16",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.8",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  });
  svg.appendChild(svgEl("path", { d: paths[kind] || paths.finding }));
  return svg;
}

/**
 * Mount the Live Status view for a running job.
 * @param {HTMLElement} container
 * @param {{ jobId: string }} params
 * @returns {() => void}
 */
export function mount(container, { jobId }) {
  let unmounted = false;
  let eventSource = null;
  let timerInterval = null;
  let navTimeout = null;
  let finished = false;
  let startedAtMs = Date.now();
  let mountTimeMs = Date.now();

  let completedSections = 0;
  let totalSections = 0;
  let hasCounterEvents = false;
  let contextDone = false;
  let sectionsStarted = false;
  let enrichmentActive = false;
  let enrichmentDone = false;
  let enrichmentSettleTimer = null;
  let insightsStarted = false;
  let finalizingStarted = false;
  const fetchedSections = new Set();

  const counterTargets = { sources: 0, findings: 0, trials: 0, images: 0 };
  const counterDisplayed = { sources: 0, findings: 0, trials: 0, images: 0 };
  const sectionRows = new Map();
  let activityCount = 0;

  // --- Header elements ---
  const topicHeading = el("h1", { class: "status-topic" }, "Preparing research run…");
  const modeBadge = el("span", { class: "mode-badge" }, "report");
  const providerPill = el("span", { class: "status-provider-chip hidden" }, "");
  const elapsedEl = el("span", { class: "status-timer", "aria-label": "Elapsed time" }, "00:00");
  const progressLabelEl = el("span", { class: "status-progress-label" }, "Initializing…");
  const progressBarFill = el("div", { class: "status-progress-fill" });
  const progressTrack = el(
    "div",
    {
      class: "status-progress-track",
      role: "progressbar",
      "aria-valuemin": "0",
      "aria-valuemax": "100",
      "aria-valuenow": "0",
      "aria-label": "Report generation progress",
    },
    progressBarFill
  );

  const cancelLink = el(
    "a",
    { href: "#/", class: "status-back-link" },
    el("span", null, "← Back to home"),
    el("span", { class: "status-back-note" }, "Run continues in the background")
  );

  const headerEl = el(
    "header",
    { class: "status-header" },
    el(
      "div",
      { class: "status-header-top" },
      el(
        "div",
        { class: "status-title-col" },
        el("div", { class: "status-meta-row" }, modeBadge, providerPill, elapsedEl),
        topicHeading
      ),
      cancelLink
    ),
    el(
      "div",
      { class: "status-progress-wrap" },
      el("div", { class: "status-progress-meta" }, progressLabelEl),
      progressTrack
    )
  );

  // --- Research Orbit SVG ---
  const cx = 210;
  const cy = 140;
  const rx = 152;
  const ry = 92;

  const orbitSvg = svgEl("svg", {
    viewBox: "0 0 420 280",
    class: "research-orbit-svg",
    role: "img",
    "aria-label": "Animated biomedical database research orbit",
  });

  const defs = svgEl("defs");
  const coreGrad = svgEl("linearGradient", {
    id: "orbit-core-grad",
    x1: "0%",
    y1: "0%",
    x2: "100%",
    y2: "100%",
  });
  coreGrad.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#14b8a6" }));
  coreGrad.appendChild(svgEl("stop", { offset: "50%", "stop-color": "#257de0" }));
  coreGrad.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#6a4ce2" }));
  defs.appendChild(coreGrad);
  orbitSvg.appendChild(defs);

  // Concentric orbit rings
  orbitSvg.appendChild(
    svgEl("ellipse", {
      cx,
      cy,
      rx,
      ry,
      class: "orbit-ring orbit-ring-outer",
    })
  );
  orbitSvg.appendChild(
    svgEl("ellipse", {
      cx,
      cy,
      rx: rx * 0.64,
      ry: ry * 0.64,
      class: "orbit-ring orbit-ring-inner",
    })
  );

  const beamsLayer = svgEl("g", { class: "orbit-beams" });
  const particlesLayer = svgEl("g", { class: "orbit-particles" });
  const satellitesLayer = svgEl("g", { class: "orbit-satellites" });
  orbitSvg.appendChild(beamsLayer);
  orbitSvg.appendChild(particlesLayer);
  orbitSvg.appendChild(satellitesLayer);

  const satelliteNodes = new Map();

  for (const sat of SATELLITES) {
    const rad = (sat.angle * Math.PI) / 180;
    const x = cx + rx * Math.cos(rad);
    const y = cy + ry * Math.sin(rad);

    // Faint spoke line
    beamsLayer.appendChild(
      svgEl("line", {
        x1: x.toFixed(1),
        y1: y.toFixed(1),
        x2: cx,
        y2: cy,
        class: "orbit-spoke",
      })
    );

    const g = svgEl("g", {
      class: "orbit-sat",
      transform: `translate(${x.toFixed(1)}, ${y.toFixed(1)})`,
    });

    const pulseRing = svgEl("circle", {
      r: "14",
      fill: sat.color,
      "fill-opacity": "0.18",
      class: "orbit-sat-pulse",
    });

    const dot = svgEl("circle", {
      r: "6.5",
      fill: sat.color,
      class: "orbit-sat-dot",
    });

    const labelOffsetY = y < cy ? -14 : 20;
    const text = svgEl("text", {
      x: "0",
      y: String(labelOffsetY),
      "text-anchor": "middle",
      class: "orbit-sat-label",
    });
    text.textContent = sat.label;

    g.appendChild(pulseRing);
    g.appendChild(dot);
    g.appendChild(text);
    satellitesLayer.appendChild(g);

    satelliteNodes.set(sat.id, { g, x, y, color: sat.color, timeout: null });
  }

  // Pulsing Core
  const coreGroup = svgEl("g", { class: "orbit-core-group" });
  coreGroup.appendChild(
    svgEl("circle", { cx, cy, r: "44", class: "orbit-core-halo" })
  );
  coreGroup.appendChild(
    svgEl("circle", { cx, cy, r: "34", fill: "url(#orbit-core-grad)", class: "orbit-core-circle" })
  );

  // Celebratory checkmark (hidden until done)
  const coreCheck = svgEl("path", {
    d: `M ${cx - 13} ${cy + 1} L ${cx - 4} ${cy + 10} L ${cx + 15} ${cy - 9}`,
    class: "orbit-core-check",
    fill: "none",
    stroke: "#ffffff",
    "stroke-width": "3.4",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
  });
  coreGroup.appendChild(coreCheck);

  const coreStageText = svgEl("text", {
    x: String(cx),
    y: String(cy + 4),
    "text-anchor": "middle",
    class: "orbit-core-label",
  });
  coreStageText.textContent = "Context";
  coreGroup.appendChild(coreStageText);
  orbitSvg.appendChild(coreGroup);

  // Stage rail
  const stageEls = new Map();
  const stageRail = el(
    "ol",
    { class: "stage-rail", "aria-label": "Pipeline stages" },
    ...STAGES.map((st, idx) => {
      const item = el(
        "li",
        { class: `stage-step${idx === 0 ? " is-active" : ""}`, dataset: { stage: st.key } },
        el("span", { class: "stage-dot", "aria-hidden": "true" }),
        el("span", { class: "stage-label" }, st.label)
      );
      stageEls.set(st.key, item);
      return item;
    })
  );

  const liveStatusLine = el(
    "p",
    { class: "orbit-status-line", "aria-live": "polite" },
    "Connecting to research pipeline…"
  );

  const orbitCard = el(
    "section",
    { class: "surface-card orbit-card", "aria-label": "Live pipeline visualization" },
    el("div", { class: "orbit-canvas-wrap" }, orbitSvg),
    liveStatusLine,
    stageRail
  );

  // --- 4 Animated Counters ---
  const counterValueEls = {};
  const counterSpecs = [
    { key: "sources", label: "Sources" },
    { key: "findings", label: "Findings" },
    { key: "trials", label: "Trials" },
    { key: "images", label: "Images" },
  ];

  const countersGrid = el(
    "section",
    { class: "counters-grid", "aria-label": "Live totals" },
    ...counterSpecs.map((c) => {
      const valEl = el("span", { class: "counter-value" }, "0");
      counterValueEls[c.key] = valEl;
      return el(
        "div",
        { class: `counter-card counter-${c.key}` },
        valEl,
        el("span", { class: "counter-label" }, c.label)
      );
    })
  );

  // --- Left column: Sections ---
  const sectionsListEl = el("ul", { class: "status-sections-list" });
  const sectionsCol = el(
    "section",
    { class: "surface-card status-col", "aria-labelledby": "status-sections-heading" },
    el(
      "div",
      { class: "status-col-head" },
      el("h2", { id: "status-sections-heading", class: "status-col-title" }, "Sections")
    ),
    sectionsListEl
  );

  // --- Right column: Live discoveries + Activity log ---
  const discoveriesListEl = el("div", {
    class: "discoveries-stream",
    "aria-live": "polite",
    "aria-relevant": "additions",
  });
  const discoveriesEmptyEl = el(
    "p",
    { class: "discoveries-empty" },
    "Discoveries will stream here as databases return papers, trials, genes, and compounds…"
  );
  discoveriesListEl.appendChild(discoveriesEmptyEl);

  const activityLogList = el("ul", { class: "activity-log-list" });
  const activityLogCount = el("span", { class: "activity-log-count" }, "0");
  const activityDetails = el(
    "details",
    { class: "activity-log" },
    el(
      "summary",
      { class: "activity-log-summary" },
      el("span", null, "Activity log"),
      activityLogCount
    ),
    activityLogList
  );

  const discoveriesCol = el(
    "section",
    { class: "surface-card status-col", "aria-labelledby": "status-discoveries-heading" },
    el(
      "div",
      { class: "status-col-head" },
      el("h2", { id: "status-discoveries-heading", class: "status-col-title" }, "Live discoveries")
    ),
    discoveriesListEl,
    activityDetails
  );

  const columnsGrid = el("div", { class: "status-columns" }, sectionsCol, discoveriesCol);

  // --- Error panel (hidden unless job errors) ---
  const errorMessageEl = el("p", { class: "status-error-msg" }, "");
  const retryBtn = el(
    "button",
    { type: "button", class: "btn btn-gradient", onClick: handleRetry },
    "Retry report"
  );
  const errorPanel = el(
    "section",
    { class: "surface-card status-error-panel hidden", role: "alert" },
    el("h2", { class: "status-error-title" }, "Report generation stopped"),
    errorMessageEl,
    el(
      "div",
      { class: "status-error-actions" },
      retryBtn,
      el("a", { href: "#/", class: "btn btn-secondary" }, "Back to home")
    )
  );

  const viewWrap = el(
    "div",
    { class: "status-view" },
    headerEl,
    errorPanel,
    orbitCard,
    countersGrid,
    columnsGrid
  );
  container.replaceChildren(viewWrap);

  // --- Animation & update helpers ---
  function startTimer() {
    if (timerInterval) {
      clearInterval(timerInterval);
    }
    const tick = () => {
      if (unmounted || finished) {
        return;
      }
      elapsedEl.textContent = formatElapsed((Date.now() - startedAtMs) / 1000);
    };
    tick();
    timerInterval = window.setInterval(tick, 1000);
  }

  function setCoreLabel(text) {
    if (!text) return;
    const clean = String(text).trim();
    if (!clean) return;
    coreStageText.textContent = clean.length > 32 ? `${clean.slice(0, 31).trimEnd()}…` : clean;
  }

  function renderStageRail() {
    if (finished) return;
    const allSectionsDone = totalSections > 0 && completedSections >= totalSections;
    const allSourcesFetched =
      allSectionsDone || (totalSections > 0 && fetchedSections.size >= totalSections);

    const states = {
      context: contextDone ? "done" : "active",
      evidence:
        allSourcesFetched || insightsStarted || finalizingStarted
          ? "done"
          : sectionsStarted
            ? "active"
            : "pending",
      synthesis:
        allSectionsDone || insightsStarted || finalizingStarted
          ? "done"
          : sectionsStarted
            ? "active"
            : "pending",
      enrichment:
        enrichmentDone || insightsStarted || finalizingStarted
          ? "done"
          : enrichmentActive
            ? "active"
            : "pending",
      insights: finalizingStarted ? "done" : insightsStarted ? "active" : "pending",
      finalizing: finalizingStarted ? "active" : "pending",
    };

    STAGES.forEach((st) => {
      const node = stageEls.get(st.key);
      if (!node) return;
      const state = states[st.key] || "pending";
      node.classList.toggle("is-done", state === "done");
      node.classList.toggle("is-active", state === "active");
    });
  }

  function touchEnrichment() {
    enrichmentActive = true;
    if (enrichmentSettleTimer) {
      clearTimeout(enrichmentSettleTimer);
      enrichmentSettleTimer = null;
    }
    enrichmentSettleTimer = window.setTimeout(() => {
      enrichmentSettleTimer = null;
      if (!unmounted && !finished && totalSections > 0 && completedSections >= totalSections) {
        enrichmentDone = true;
        renderStageRail();
      }
    }, 3500);
    renderStageRail();
  }

  function setStage(stageKey) {
    if (stageKey === "context") {
      renderStageRail();
      return;
    }
    if (stageKey === "sections" || stageKey === "evidence" || stageKey === "synthesis") {
      contextDone = true;
      sectionsStarted = true;
    } else if (stageKey === "enrichment") {
      touchEnrichment();
      return;
    } else if (stageKey === "insights") {
      contextDone = true;
      enrichmentDone = true;
      insightsStarted = true;
    } else if (stageKey === "finalizing") {
      contextDone = true;
      enrichmentDone = true;
      finalizingStarted = true;
    }
    renderStageRail();
  }

  function pulseSatellite(satId, isReplay) {
    if (isReplay) {
      return;
    }
    const sat = satelliteNodes.get(satId);
    if (!sat) {
      return;
    }

    sat.g.classList.add("is-lit");
    if (sat.timeout) {
      clearTimeout(sat.timeout);
    }
    sat.timeout = window.setTimeout(() => {
      sat.g.classList.remove("is-lit");
    }, 900);

    if (prefersReducedMotion()) {
      return;
    }

    // Spawn animated particle travelling from satellite to core
    const particle = svgEl("circle", {
      r: "3.5",
      fill: sat.color,
      cx: sat.x.toFixed(1),
      cy: sat.y.toFixed(1),
      class: "orbit-particle",
    });
    particlesLayer.appendChild(particle);

    const start = performance.now();
    const duration = 620;
    const step = (now) => {
      if (unmounted) {
        particle.remove();
        return;
      }
      const t = Math.min(1, (now - start) / duration);
      // Ease-out cubic
      const ease = 1 - Math.pow(1 - t, 3);
      const px = sat.x + (cx - sat.x) * ease;
      const py = sat.y + (cy - sat.y) * ease;
      particle.setAttribute("cx", px.toFixed(1));
      particle.setAttribute("cy", py.toFixed(1));
      particle.setAttribute("opacity", String((1 - t * 0.65).toFixed(2)));
      if (t < 1) {
        requestAnimationFrame(step);
      } else {
        particle.remove();
      }
    };
    requestAnimationFrame(step);
  }

  function setCounter(key, nextValue, isReplay) {
    const target = Math.max(counterTargets[key] || 0, Number(nextValue) || 0);
    counterTargets[key] = target;
    const node = counterValueEls[key];
    if (!node) {
      return;
    }

    if (isReplay || prefersReducedMotion()) {
      counterDisplayed[key] = target;
      node.textContent = fmtNumber(target);
      return;
    }

    const from = counterDisplayed[key] || 0;
    if (from === target) {
      return;
    }
    const start = performance.now();
    const duration = 380;
    const animate = (now) => {
      if (unmounted) {
        return;
      }
      const t = Math.min(1, (now - start) / duration);
      const val = Math.round(from + (target - from) * (1 - Math.pow(1 - t, 2)));
      counterDisplayed[key] = val;
      node.textContent = fmtNumber(val);
      if (t < 1) {
        requestAnimationFrame(animate);
      } else {
        counterDisplayed[key] = target;
        node.textContent = fmtNumber(target);
      }
    };
    requestAnimationFrame(animate);
  }

  function updateProgress(completed, total) {
    if (typeof total === "number" && total > 0) {
      totalSections = total;
    }
    if (typeof completed === "number" && completed >= 0) {
      completedSections = Math.max(completedSections, completed);
    }
    const denom = Math.max(totalSections, sectionRows.size, 1);
    const pct = finished
      ? 100
      : Math.min(98, Math.round((completedSections / denom) * 100));
    progressBarFill.style.width = `${pct}%`;
    progressTrack.setAttribute("aria-valuenow", String(pct));
    if (totalSections > 0) {
      progressLabelEl.textContent = `${Math.min(completedSections, totalSections)} of ${totalSections} sections`;
    }
  }

  function ensureSectionRow(key, title) {
    if (!key) {
      return null;
    }
    if (sectionRows.has(key)) {
      return sectionRows.get(key);
    }

    const statusBadge = el("span", { class: "sec-row-badge" }, "Queued");
    const detailEl = el("span", { class: "sec-row-detail" }, "");
    const findingEl = el("p", { class: "sec-row-finding hidden" }, "");

    const li = el(
      "li",
      { class: "sec-row", dataset: { state: "queued" } },
      el(
        "div",
        { class: "sec-row-main" },
        el("span", { class: "sec-row-indicator", "aria-hidden": "true" }),
        el(
          "div",
          { class: "sec-row-copy" },
          el("span", { class: "sec-row-title" }, title || key),
          detailEl
        ),
        statusBadge
      ),
      findingEl
    );

    sectionsListEl.appendChild(li);
    const row = { li, statusBadge, detailEl, findingEl, countedSources: 0 };
    sectionRows.set(key, row);
    return row;
  }

  function addDiscovery(data, isReplay) {
    if (!data || !data.title) {
      return;
    }
    if (discoveriesEmptyEl.parentNode === discoveriesListEl) {
      discoveriesEmptyEl.remove();
    }

    const kind = data.kind || "finding";
    const href = safeHttpUrl(data.url);

    const titleNode = href
      ? el(
          "a",
          {
            href,
            target: "_blank",
            rel: "noopener noreferrer",
            class: "discovery-link",
          },
          data.title
        )
      : el("span", { class: "discovery-title" }, data.title);

    const card = el(
      "article",
      { class: `discovery-card kind-${kind}${isReplay ? "" : " is-entering"}` },
      el("span", { class: "discovery-icon", "aria-hidden": "true" }, createDiscoveryIcon(kind)),
      el(
        "div",
        { class: "discovery-body" },
        titleNode,
        data.detail ? el("p", { class: "discovery-detail" }, data.detail) : null
      )
    );

    discoveriesListEl.prepend(card);

    if (!isReplay) {
      requestAnimationFrame(() => {
        card.classList.remove("is-entering");
      });
    }

    // Cap at 60 cards; fade out and remove oldest
    while (discoveriesListEl.children.length > MAX_DISCOVERIES) {
      const oldest = discoveriesListEl.lastElementChild;
      if (oldest) {
        oldest.remove();
      } else {
        break;
      }
    }
  }

  function addActivityLog(evt) {
    const msg = evt.message || evt.data?.label || evt.data?.title || evt.type;
    if (!msg) {
      return;
    }
    activityCount += 1;
    activityLogCount.textContent = String(activityCount);
    const li = el(
      "li",
      { class: "activity-log-item" },
      el("span", { class: "activity-log-time" }, formatTimeShort(evt.ts)),
      el("span", { class: "activity-log-text" }, msg)
    );
    activityLogList.prepend(li);
    while (activityLogList.children.length > 120) {
      activityLogList.lastElementChild?.remove();
    }
  }

  function showErrorState(message) {
    finished = true;
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }
    viewWrap.classList.add("is-error");
    errorMessageEl.textContent = message || "An unexpected error occurred during report generation.";
    errorPanel.classList.remove("hidden");
    liveStatusLine.textContent = "Generation failed.";
    coreStageText.textContent = "Error";
  }

  function handleDoneCelebration(mode, slug) {
    finished = true;
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }

    // Mark all stages done
    STAGES.forEach((st) => {
      const node = stageEls.get(st.key);
      if (node) {
        node.classList.remove("is-active");
        node.classList.add("is-done");
      }
    });

    progressBarFill.style.width = "100%";
    progressTrack.setAttribute("aria-valuenow", "100");
    progressLabelEl.textContent = totalSections > 0
      ? `${totalSections} of ${totalSections} sections · Complete`
      : "Complete";
    liveStatusLine.textContent = "Report ready! Opening dossier…";
    viewWrap.classList.add("is-complete");

    if (mode && slug) {
      const delay = prefersReducedMotion() ? 450 : 1200;
      navTimeout = window.setTimeout(() => {
        if (!unmounted) {
          window.location.hash = `#/report/${encodeURIComponent(mode)}/${encodeURIComponent(slug)}`;
        }
      }, delay);
    }
  }

  function handleEvent(evt) {
    if (unmounted || !evt || typeof evt !== "object") {
      return;
    }

    if (evt.type === "stream_error") {
      if (!finished && evt.readyState === EventSource.CLOSED) {
        // Re-check job state once if stream closed unexpectedly
        api.job(jobId).then((j) => {
          if (unmounted || finished) return;
          if (j.state === "done" && j.slug) {
            handleDoneCelebration(j.mode, j.slug);
          } else if (j.state === "error") {
            showErrorState(j.error || "Report generation failed.");
          }
        }).catch(() => {});
      }
      return;
    }

    const eventTsMs = evt.ts ? Date.parse(evt.ts) : NaN;
    const isReplay =
      Date.now() - mountTimeMs < 250 ||
      (!Number.isNaN(eventTsMs) && Date.now() - eventTsMs > 1800);

    addActivityLog(evt);

    const data = evt.data || {};
    if (evt.message) {
      liveStatusLine.textContent = evt.message;
      setCoreLabel(evt.message);
    }
    if (typeof evt.total === "number" || typeof evt.completed === "number") {
      updateProgress(evt.completed, evt.total);
    }

    switch (evt.type) {
      case "report_started": {
        if (data.topic) {
          topicHeading.textContent = data.topic;
          document.title = `Researching ${data.topic} — AIMS`;
        }
        if (data.mode) {
          modeBadge.textContent = modeLabel(data.mode);
          modeBadge.className = `mode-badge mode-${data.mode}`;
        }
        if (data.provider_label) {
          providerPill.textContent = data.provider_label;
          providerPill.classList.remove("hidden");
        }
        if (Array.isArray(data.sections)) {
          totalSections = data.sections.length;
          for (const sec of data.sections) {
            ensureSectionRow(sec.key, sec.title);
          }
          updateProgress(0, totalSections);
        }
        setStage("context");
        break;
      }

      case "stage": {
        if (data.stage) {
          setStage(data.stage);
        }
        if (data.label) {
          liveStatusLine.textContent = data.label;
          setCoreLabel(data.label);
        }
        break;
      }

      case "context_fetched": {
        contextDone = true;
        renderStageRail();
        pulseSatellite("wikipedia", isReplay);
        break;
      }

      case "section_started": {
        contextDone = true;
        sectionsStarted = true;
        renderStageRail();
        const row = ensureSectionRow(evt.section_key, evt.section_title);
        if (row) {
          row.li.dataset.state = "searching";
          row.statusBadge.textContent = "Searching";
          row.detailEl.textContent = evt.message || "Querying biomedical databases…";
        }
        if (!evt.message && (evt.section_title || evt.section_key)) {
          setCoreLabel(`Searching · ${evt.section_title || evt.section_key}`);
        }
        pulseSatellite(inferSatelliteId(evt), isReplay);
        break;
      }

      case "sources_fetched": {
        contextDone = true;
        sectionsStarted = true;
        if (evt.section_key) {
          fetchedSections.add(evt.section_key);
        }
        renderStageRail();
        const row = ensureSectionRow(evt.section_key, evt.section_title);
        const count = typeof evt.sources_count === "number" ? evt.sources_count : 0;
        if (row) {
          row.li.dataset.state = "writing";
          row.statusBadge.textContent = count > 0 ? `Reading ${count}` : "Writing";
          const titles = Array.isArray(data.titles) ? data.titles : [];
          row.detailEl.textContent =
            titles.length > 0
              ? `Reading ${count} sources · ${titles[0]}`
              : `Synthesizing ${count} retrieved sources…`;
          if (!hasCounterEvents && count > row.countedSources) {
            const delta = count - row.countedSources;
            row.countedSources = count;
            setCounter("sources", counterTargets.sources + delta, isReplay);
          }
        }
        if (count > 0 && (evt.section_title || evt.section_key)) {
          setCoreLabel(`Reading ${count} sources · ${evt.section_title || evt.section_key}`);
        }
        pulseSatellite(inferSatelliteId(evt), isReplay);
        break;
      }

      case "section_done": {
        contextDone = true;
        sectionsStarted = true;
        if (evt.section_key) {
          fetchedSections.add(evt.section_key);
        }
        const row = ensureSectionRow(evt.section_key, evt.section_title);
        const status = evt.status || "ok";
        if (row) {
          row.li.dataset.state = status === "evidence_only" ? "evidence_only" : "done";
          row.statusBadge.textContent =
            status === "evidence_only"
              ? "Evidence-only"
              : status === "refused"
                ? "Partial"
                : "Done ✓";
          const findingsCount = typeof data.findings === "number" ? data.findings : null;
          row.detailEl.textContent =
            findingsCount !== null
              ? `${findingsCount} ${findingsCount === 1 ? "finding" : "findings"}`
              : evt.message || "Completed";

          const topFindings = Array.isArray(data.top_findings) ? data.top_findings : [];
          if (topFindings[0]) {
            row.findingEl.textContent = topFindings[0];
            row.findingEl.classList.remove("hidden");
          }

          if (!hasCounterEvents && findingsCount) {
            setCounter("findings", counterTargets.findings + findingsCount, isReplay);
          }
        }
        completedSections = Math.max(completedSections, (evt.completed ?? completedSections + 1));
        updateProgress(completedSections, evt.total || totalSections);
        renderStageRail();
        break;
      }

      case "section_failed": {
        contextDone = true;
        sectionsStarted = true;
        if (evt.section_key) {
          fetchedSections.add(evt.section_key);
        }
        const row = ensureSectionRow(evt.section_key, evt.section_title);
        if (row) {
          row.li.dataset.state = "failed";
          row.statusBadge.textContent = "Failed";
          row.detailEl.textContent = evt.message || "Section failed";
        }
        completedSections = Math.max(completedSections, (evt.completed ?? completedSections + 1));
        updateProgress(completedSections, evt.total || totalSections);
        renderStageRail();
        break;
      }

      case "discovery": {
        if (data.kind === "image" || data.kind === "gene" || data.kind === "drug" || data.kind === "trial") {
          touchEnrichment();
        }
        addDiscovery(data, isReplay);
        pulseSatellite(inferSatelliteId(evt), isReplay);
        if (!hasCounterEvents) {
          if (data.kind === "trial") {
            setCounter("trials", counterTargets.trials + 1, isReplay);
          } else if (data.kind === "image") {
            setCounter("images", counterTargets.images + 1, isReplay);
          }
        }
        break;
      }

      case "counter": {
        hasCounterEvents = true;
        if (typeof data.sources === "number") setCounter("sources", data.sources, isReplay);
        if (typeof data.findings === "number") setCounter("findings", data.findings, isReplay);
        if (typeof data.trials === "number") setCounter("trials", data.trials, isReplay);
        if (typeof data.images === "number") setCounter("images", data.images, isReplay);
        break;
      }

      case "report_done": {
        setStage("finalizing");
        break;
      }

      case "done": {
        if (data.topic) {
          topicHeading.textContent = data.topic;
        }
        handleDoneCelebration(data.mode, data.slug);
        break;
      }

      case "error": {
        showErrorState(evt.message || data.detail || "Report generation failed.");
        break;
      }

      default:
        break;
    }
  }

  async function handleRetry() {
    let savedPayload = null;
    try {
      const raw =
        sessionStorage.getItem(`aims:run:${jobId}`) ||
        sessionStorage.getItem("aims:lastRunRequest");
      if (raw) {
        savedPayload = JSON.parse(raw);
      }
    } catch (_e) {
      savedPayload = null;
    }

    if (!savedPayload || !savedPayload.topic) {
      window.location.hash = "#/";
      return;
    }

    retryBtn.disabled = true;
    retryBtn.textContent = "Retrying…";
    try {
      const res = await api.createReport(savedPayload);
      try {
        sessionStorage.setItem(`aims:run:${res.id}`, JSON.stringify(savedPayload));
      } catch (_e) {}
      window.location.hash = `#/run/${encodeURIComponent(res.id)}`;
    } catch (err) {
      retryBtn.disabled = false;
      retryBtn.textContent = "Retry report";
      errorMessageEl.textContent = err.message || "Could not restart report.";
    }
  }

  async function init() {
    try {
      const job = await api.job(jobId);
      if (unmounted) {
        return;
      }

      if (job.topic) {
        topicHeading.textContent = job.topic;
        document.title = `Researching ${job.topic} — AIMS`;
      }
      if (job.mode) {
        modeBadge.textContent = modeLabel(job.mode);
        modeBadge.className = `mode-badge mode-${job.mode}`;
      }
      if (job.started_at) {
        const parsed = Date.parse(job.started_at);
        if (!Number.isNaN(parsed)) {
          startedAtMs = parsed;
        }
      }

      if (job.state === "done" && job.slug) {
        window.location.hash = `#/report/${encodeURIComponent(job.mode)}/${encodeURIComponent(job.slug)}`;
        return;
      }

      if (job.state === "error") {
        showErrorState(job.error || "Report generation failed.");
        return;
      }

      startTimer();
      mountTimeMs = Date.now();
      eventSource = api.events(jobId, handleEvent);
    } catch (err) {
      if (!unmounted) {
        showErrorState(err.message || "This research run could not be found.");
      }
    }
  }

  init();

  return () => {
    unmounted = true;
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    if (timerInterval) {
      clearInterval(timerInterval);
      timerInterval = null;
    }
    if (navTimeout) {
      clearTimeout(navTimeout);
      navTimeout = null;
    }
    if (enrichmentSettleTimer) {
      clearTimeout(enrichmentSettleTimer);
      enrichmentSettleTimer = null;
    }
    for (const sat of satelliteNodes.values()) {
      if (sat.timeout) {
        clearTimeout(sat.timeout);
      }
    }
  };
}
