/**
 * Home screen (#/) — Hero command bar, collapsible Customize panel, and Saved Reports Library.
 */

import { api } from "./api.js";
import { getActiveProvider, onProviderChange } from "./providers.js";
import { el, fmtDate, fmtNumber, modeLabel } from "./util.js";

const EXAMPLES = [
  { label: "Lung Cancer", mode: "medical" },
  { label: "Migraine", mode: "medical" },
  { label: "Type 2 Diabetes", mode: "medical" },
  { label: "Metformin", mode: "research" },
  { label: "Semaglutide", mode: "research" },
  { label: "BRCA1", mode: "research" },
];

const TILE_GRADIENTS = [
  "linear-gradient(135deg, #0d9488 0%, #257de0 60%, #4f46e5 100%)",
  "linear-gradient(135deg, #257de0 0%, #6a4ce2 100%)",
  "linear-gradient(135deg, #0f766e 0%, #0284c7 100%)",
  "linear-gradient(135deg, #3b82f6 0%, #8b5cf6 100%)",
  "linear-gradient(135deg, #14b8a6 0%, #0ea5e9 55%, #6366f1 100%)",
  "linear-gradient(135deg, #0284c7 0%, #4338ca 100%)",
];

function hashString(str) {
  let h = 0;
  for (let i = 0; i < str.length; i++) {
    h = (h * 31 + str.charCodeAt(i)) | 0;
  }
  return Math.abs(h);
}

function notifyToast(message, tone = "info") {
  window.dispatchEvent(
    new CustomEvent("aims:toast", { detail: { message, tone } })
  );
}

function createIconSvg(pathD, size = 16) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.9");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", pathD);
  svg.appendChild(path);
  return svg;
}

/**
 * Mount the Home view into container.
 * @param {HTMLElement} container
 * @param {{ scrollToLibrary?: boolean }} [params]
 * @returns {() => void} cleanup function
 */
export function mount(container, params = {}) {
  let unmounted = false;
  let mode = "medical";
  let customizeOpen = false;
  let submitting = false;

  let sectionsList = [];
  let selectedSections = new Set();
  let categoriesList = [];
  let selectedCategories = new Set();
  let useLlmUserChoice = true;
  let enrichEnabled = true;

  let allReports = [];
  const libraryOnly = Boolean(params.scrollToLibrary);
  const RECENT_LIMIT = 3;
  let libraryLoaded = false;
  let libraryError = null;
  let searchQuery = "";
  let confirmingDeleteKey = null;

  // --- Form elements ---
  const topicInput = el("input", {
    type: "text",
    id: "home-topic-input",
    name: "topic",
    class: "command-input",
    maxlength: "200",
    required: true,
    autocomplete: "off",
    placeholder: "Enter a disease or condition, e.g. Migraine…",
    "aria-label": "Biomedical research topic",
  });

  const medicalBtn = el(
    "button",
    {
      type: "button",
      class: "seg-btn is-active",
      "aria-pressed": "true",
      dataset: { mode: "medical" },
      onClick: () => setMode("medical"),
    },
    modeLabel("medical")
  );

  const researchBtn = el(
    "button",
    {
      type: "button",
      class: "seg-btn",
      "aria-pressed": "false",
      dataset: { mode: "research" },
      onClick: () => setMode("research"),
    },
    modeLabel("research")
  );

  const modeSegment = el(
    "div",
    { class: "segmented-control", role: "group", "aria-label": "What is the report about?" },
    medicalBtn,
    researchBtn
  );

  const MODE_HINTS = {
    medical:
      "Disease report: symptoms, causes, diagnosis, treatments, trials and new research for a condition.",
    research:
      "Drug or gene report: how it works, uses, safety, approvals and studies for one drug, molecule or gene.",
  };
  const MODE_PLACEHOLDERS = {
    medical: "Enter a disease or condition, e.g. Migraine…",
    research: "Enter a drug, molecule or gene, e.g. Metformin…",
  };
  const modeHintEl = el(
    "p",
    { class: "mode-hint", id: "mode-hint", "aria-live": "polite" },
    MODE_HINTS.medical
  );

  const submitBtn = el(
    "button",
    { type: "submit", class: "btn btn-gradient command-submit" },
    el("span", { class: "btn-label" }, "Generate report"),
    createIconSvg("M5 12h14M13 6l6 6-6 6", 16)
  );

  const formErrorEl = el("div", {
    class: "form-error-banner hidden",
    role: "alert",
  });

  // Example chips
  const exampleRow = el(
    "div",
    { class: "example-chips", role: "group", "aria-label": "Example topics" },
    el("span", { class: "example-label" }, "Try:"),
    ...EXAMPLES.map((ex) =>
      el(
        "button",
        {
          type: "button",
          class: "example-chip",
          onClick: () => {
            topicInput.value = ex.label;
            setMode(ex.mode);
            clearFormError();
            topicInput.focus();
          },
        },
        el("span", null, ex.label),
        el("span", { class: `chip-mode-dot mode-${ex.mode}`, "aria-hidden": "true" })
      )
    )
  );

  // Customize disclosure
  const customizeSummaryEl = el("span", { class: "customize-summary" }, "All sections · Enriched");
  const customizeChevron = createIconSvg("M6 9l6 6 6-6", 16);
  const customizeToggleBtn = el(
    "button",
    {
      type: "button",
      class: "customize-toggle",
      "aria-expanded": "false",
      "aria-controls": "customize-panel",
      onClick: () => {
        customizeOpen = !customizeOpen;
        customizeToggleBtn.setAttribute("aria-expanded", String(customizeOpen));
        customizePanel.classList.toggle("hidden", !customizeOpen);
      },
    },
    el(
      "span",
      { class: "customize-toggle-left" },
      createIconSvg("M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6", 15),
      el("span", null, "Customize"),
      customizeSummaryEl
    ),
    customizeChevron
  );

  const sectionsChipsWrap = el("div", {
    class: "chip-grid",
    role: "group",
    "aria-label": "Report sections",
  });

  const categoriesChipsWrap = el("div", {
    class: "chip-grid",
    role: "group",
    "aria-label": "Treatment categories",
  });

  const categoriesBlock = el(
    "div",
    { class: "customize-block" },
    el(
      "div",
      { class: "customize-block-head" },
      el("span", { class: "customize-block-title" }, "Treatment categories"),
      el(
        "div",
        { class: "inline-links" },
        el(
          "button",
          {
            type: "button",
            class: "text-btn",
            onClick: () => {
              selectedCategories = new Set(categoriesList);
              renderCategoryChips();
            },
          },
          "All"
        ),
        el("span", { class: "sep", "aria-hidden": "true" }, "·"),
        el(
          "button",
          {
            type: "button",
            class: "text-btn",
            onClick: () => {
              selectedCategories = new Set();
              renderCategoryChips();
            },
          },
          "None"
        )
      )
    ),
    categoriesChipsWrap
  );

  const llmSwitchInput = el("input", {
    type: "checkbox",
    id: "switch-use-llm",
    role: "switch",
    class: "switch-input",
    checked: true,
    onChange: () => {
      useLlmUserChoice = llmSwitchInput.checked;
      updateCustomizeSummary();
    },
  });
  const llmSwitchHint = el(
    "span",
    { class: "switch-hint" },
    "Synthesize structured, citation-checked findings with the active AI provider."
  );
  const llmSwitchWrap = el(
    "label",
    { class: "switch-card", for: "switch-use-llm" },
    el(
      "span",
      { class: "switch-copy" },
      el("span", { class: "switch-title" }, "Use AI synthesis"),
      llmSwitchHint
    ),
    el("span", { class: "switch-track" }, llmSwitchInput, el("span", { class: "switch-thumb" }))
  );

  const enrichSwitchInput = el("input", {
    type: "checkbox",
    id: "switch-enrich",
    role: "switch",
    class: "switch-input",
    checked: true,
    onChange: () => {
      enrichEnabled = enrichSwitchInput.checked;
      updateCustomizeSummary();
    },
  });
  const enrichSwitchWrap = el(
    "label",
    { class: "switch-card", for: "switch-enrich" },
    el(
      "span",
      { class: "switch-copy" },
      el("span", { class: "switch-title" }, "Images & extra data sources"),
      el(
        "span",
        { class: "switch-hint" },
        "Include Wikimedia/PubChem visuals, Open Targets gene-drug links, FAERS safety data, and charts."
      )
    ),
    el("span", { class: "switch-track" }, enrichSwitchInput, el("span", { class: "switch-thumb" }))
  );

  const customizePanel = el(
    "div",
    { id: "customize-panel", class: "customize-panel hidden" },
    el(
      "div",
      { class: "customize-block" },
      el(
        "div",
        { class: "customize-block-head" },
        el("span", { class: "customize-block-title" }, "Sections"),
        el(
          "div",
          { class: "inline-links" },
          el(
            "button",
            {
              type: "button",
              class: "text-btn",
              onClick: () => {
                selectedSections = new Set(sectionsList.map((s) => s.key));
                renderSectionChips();
                updateCustomizeSummary();
              },
            },
            "All"
          ),
          el("span", { class: "sep", "aria-hidden": "true" }, "·"),
          el(
            "button",
            {
              type: "button",
              class: "text-btn",
              onClick: () => {
                selectedSections = new Set();
                renderSectionChips();
                updateCustomizeSummary();
              },
            },
            "None"
          )
        )
      ),
      sectionsChipsWrap
    ),
    categoriesBlock,
    el("div", { class: "customize-switches" }, llmSwitchWrap, enrichSwitchWrap)
  );

  const commandForm = el(
    "form",
    { class: "command-form", novalidate: true, onSubmit: handleSubmit },
    el(
      "div",
      { class: "command-bar" },
      el("div", { class: "command-input-wrap" }, topicInput),
      el("div", { class: "command-controls" }, modeSegment, submitBtn)
    ),
    modeHintEl,
    formErrorEl,
    exampleRow,
    el("div", { class: "customize-wrap" }, customizeToggleBtn, customizePanel)
  );

  const heroSection = el(
    "section",
    { class: "home-hero", "aria-labelledby": "hero-heading" },
    el("div", { class: "hero-aurora", "aria-hidden": "true" }),
    el("div", { class: "hero-grid-bg", "aria-hidden": "true" }),
    el(
      "div",
      { class: "hero-inner" },
      el(
        "div",
        { class: "hero-eyebrow" },
        el("span", { class: "eyebrow-dot", "aria-hidden": "true" }),
        "Evidence-grounded biomedical intelligence"
      ),
      el("h1", { id: "hero-heading", class: "hero-title" }, "Ask the literature."),
      el(
        "p",
        { class: "hero-subtitle" },
        "Synthesize peer-reviewed papers, clinical trials, molecular data, and safety signals into a citation-checked research dossier."
      ),
      commandForm
    )
  );

  // --- Library section ---
  // "New report" (#/) shows the form plus the latest few reports; "Library" (#/library) is its
  // own page listing every saved report.
  const viewAllLink = el("a", { href: "#/library", class: "library-view-all", hidden: "" }, "");
  const libraryCountEl = el("span", { class: "library-count" }, "");
  const searchInput = el("input", {
    type: "search",
    class: "library-search-input",
    placeholder: "Filter saved reports…",
    "aria-label": "Filter saved reports",
    onInput: () => {
      searchQuery = searchInput.value.trim().toLowerCase();
      renderLibrary();
    },
  });

  const libraryGrid = el("div", {
    class: "library-grid",
    "aria-live": "polite",
  });

  const librarySection = el(
    "section",
    { id: "library", class: "library-section", "aria-labelledby": "library-heading" },
    el(
      "div",
      { class: "library-header" },
      el(
        "div",
        { class: "library-heading-group" },
        el(
          libraryOnly ? "h1" : "h2",
          { id: "library-heading", class: "library-title" },
          libraryOnly ? "Library" : "Recent reports"
        ),
        libraryCountEl
      ),
      el(
        "div",
        { class: "library-search-wrap" },
        createIconSvg("M21 21l-4.35-4.35M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16z", 15),
        searchInput
      )
    ),
    libraryGrid,
    viewAllLink
  );

  const pageWrap = libraryOnly
    ? el("div", { class: "home-view library-view" }, librarySection)
    : el("div", { class: "home-view" }, heroSection, librarySection);
  container.replaceChildren(pageWrap);

  // --- Helpers ---
  function showFormError(msg) {
    formErrorEl.textContent = msg;
    formErrorEl.classList.remove("hidden");
  }

  function clearFormError() {
    formErrorEl.textContent = "";
    formErrorEl.classList.add("hidden");
  }

  function syncProviderState(provider) {
    const isOffline = !provider || !provider.id || provider.id === "none";
    if (isOffline) {
      llmSwitchInput.checked = false;
      llmSwitchInput.disabled = true;
      llmSwitchWrap.classList.add("is-disabled");
      llmSwitchHint.textContent =
        "Disabled while Offline mode is selected. Pick an AI provider in the top bar to enable AI synthesis.";
    } else {
      llmSwitchInput.disabled = false;
      llmSwitchInput.checked = useLlmUserChoice;
      llmSwitchWrap.classList.remove("is-disabled");
      const label = provider.label || provider.id;
      llmSwitchHint.textContent = `Synthesize structured, citation-checked findings using ${label}.`;
    }
    updateCustomizeSummary();
  }

  function updateCustomizeSummary() {
    const parts = [];
    if (sectionsList.length > 0) {
      if (selectedSections.size === sectionsList.length) {
        parts.push("All sections");
      } else {
        parts.push(`${selectedSections.size} of ${sectionsList.length} sections`);
      }
    }
    if (llmSwitchInput.disabled || !llmSwitchInput.checked) {
      parts.push("Evidence-only");
    }
    if (!enrichEnabled) {
      parts.push("No extras");
    }
    customizeSummaryEl.textContent = parts.join(" · ") || "Default options";
  }

  function setMode(nextMode) {
    if (nextMode !== "medical" && nextMode !== "research") {
      return;
    }
    const changed = mode !== nextMode;
    mode = nextMode;
    medicalBtn.classList.toggle("is-active", mode === "medical");
    medicalBtn.setAttribute("aria-pressed", String(mode === "medical"));
    researchBtn.classList.toggle("is-active", mode === "research");
    researchBtn.setAttribute("aria-pressed", String(mode === "research"));
    categoriesBlock.classList.toggle("hidden", mode !== "medical");
    modeHintEl.textContent = MODE_HINTS[mode];
    topicInput.setAttribute("placeholder", MODE_PLACEHOLDERS[mode]);
    if (changed) {
      loadSections(mode);
    }
  }

  function renderSectionChips() {
    if (sectionsList.length === 0) {
      sectionsChipsWrap.replaceChildren(
        el("span", { class: "muted-inline" }, "Loading sections…")
      );
      return;
    }

    const frag = document.createDocumentFragment();
    for (const sec of sectionsList) {
      const isSelected = selectedSections.has(sec.key);
      const chip = el(
        "button",
        {
          type: "button",
          class: `select-chip${isSelected ? " is-selected" : ""}`,
          "aria-pressed": String(isSelected),
          title: sec.description || sec.title,
          onClick: () => {
            if (selectedSections.has(sec.key)) {
              selectedSections.delete(sec.key);
            } else {
              selectedSections.add(sec.key);
            }
            renderSectionChips();
            updateCustomizeSummary();
          },
        },
        el("span", { class: "select-chip-check", "aria-hidden": "true" }, isSelected ? "✓" : "+"),
        el("span", null, sec.title)
      );
      frag.appendChild(chip);
    }
    sectionsChipsWrap.replaceChildren(frag);
  }

  function renderCategoryChips() {
    if (categoriesList.length === 0) {
      categoriesChipsWrap.replaceChildren(
        el("span", { class: "muted-inline" }, "No categories available.")
      );
      return;
    }

    const frag = document.createDocumentFragment();
    for (const cat of categoriesList) {
      const isSelected = selectedCategories.has(cat);
      const chip = el(
        "button",
        {
          type: "button",
          class: `select-chip${isSelected ? " is-selected" : ""}`,
          "aria-pressed": String(isSelected),
          onClick: () => {
            if (selectedCategories.has(cat)) {
              selectedCategories.delete(cat);
            } else {
              selectedCategories.add(cat);
            }
            renderCategoryChips();
          },
        },
        el("span", { class: "select-chip-check", "aria-hidden": "true" }, isSelected ? "✓" : "+"),
        el("span", null, cat)
      );
      frag.appendChild(chip);
    }
    categoriesChipsWrap.replaceChildren(frag);
  }

  async function loadSections(targetMode) {
    sectionsChipsWrap.replaceChildren(
      el("span", { class: "muted-inline" }, "Loading sections…")
    );
    try {
      const data = await api.sections(targetMode);
      if (unmounted || targetMode !== mode) {
        return;
      }
      sectionsList = Array.isArray(data) ? data : [];
      selectedSections = new Set(sectionsList.map((s) => s.key));
      renderSectionChips();
      updateCustomizeSummary();
    } catch (err) {
      if (unmounted) {
        return;
      }
      sectionsChipsWrap.replaceChildren(
        el("span", { class: "muted-inline" }, err.message || "Could not load sections.")
      );
    }
  }

  async function loadCategories() {
    try {
      const data = await api.categories();
      if (unmounted) {
        return;
      }
      categoriesList = Array.isArray(data) ? data : [];
      selectedCategories = new Set(categoriesList);
      renderCategoryChips();
    } catch (_err) {
      if (!unmounted) {
        categoriesList = [];
        renderCategoryChips();
      }
    }
  }

  function createFallbackTile(topic) {
    const initial = (topic || "?").trim().charAt(0).toUpperCase() || "?";
    const gradient = TILE_GRADIENTS[hashString(topic || "aims") % TILE_GRADIENTS.length];
    return el(
      "div",
      { class: "report-card-tile", style: { background: gradient }, "aria-hidden": "true" },
      el("span", { class: "report-card-initial" }, initial)
    );
  }

  function renderLibrary() {
    if (!libraryLoaded) {
      libraryGrid.replaceChildren(
        el("div", { class: "library-skeleton-card" }),
        el("div", { class: "library-skeleton-card" }),
        el("div", { class: "library-skeleton-card" })
      );
      return;
    }

    if (libraryError) {
      libraryGrid.replaceChildren(
        el(
          "div",
          { class: "library-empty" },
          el("p", { class: "library-empty-title" }, "Could not load saved reports"),
          el("p", { class: "library-empty-desc" }, libraryError),
          el(
            "button",
            { type: "button", class: "btn btn-secondary btn-sm", onClick: loadReports },
            "Try again"
          )
        )
      );
      return;
    }

    const filtered = searchQuery
      ? allReports.filter((r) => {
          const hay = `${r.topic || ""} ${r.mode || ""} ${r.slug || ""}`.toLowerCase();
          return hay.includes(searchQuery);
        })
      : allReports;

    libraryCountEl.textContent =
      allReports.length === 0
        ? ""
        : searchQuery
          ? `${filtered.length} of ${allReports.length}`
          : `${allReports.length}`;

    if (allReports.length === 0) {
      libraryGrid.replaceChildren(
        el(
          "div",
          { class: "library-empty" },
          el("p", { class: "library-empty-title" }, "No saved reports yet"),
          el(
            "p",
            { class: "library-empty-desc" },
            libraryOnly
              ? "Open New report to generate your first evidence-grounded report."
              : "Enter a biomedical topic above or pick an example chip to generate your first evidence-grounded report."
          )
        )
      );
      return;
    }

    if (filtered.length === 0) {
      libraryGrid.replaceChildren(
        el(
          "div",
          { class: "library-empty" },
          el("p", { class: "library-empty-title" }, "No matching reports"),
          el(
            "p",
            { class: "library-empty-desc" },
            `Nothing in your library matches "${searchInput.value.trim()}".`
          )
        )
      );
      return;
    }

    const frag = document.createDocumentFragment();
    const shown = libraryOnly ? filtered : filtered.slice(0, RECENT_LIMIT);
    if (!libraryOnly && filtered.length > shown.length) {
      viewAllLink.textContent = `View all ${filtered.length} reports in the Library →`;
      viewAllLink.removeAttribute("hidden");
    } else {
      viewAllLink.setAttribute("hidden", "");
    }

    for (const report of shown) {
      const key = `${report.mode}/${report.slug}`;
      const href = `#/report/${encodeURIComponent(report.mode)}/${encodeURIComponent(report.slug)}`;
      const isConfirming = confirmingDeleteKey === key;

      const mediaWrap = el("div", { class: "report-card-media" });
      if (report.hero_image) {
        const img = el("img", {
          src: api.imageUrl(report.mode, report.slug, report.hero_image),
          alt: `${report.topic} illustration`,
          class: "report-card-img",
          loading: "lazy",
        });
        img.addEventListener("error", () => {
          mediaWrap.replaceChildren(createFallbackTile(report.topic));
        });
        mediaWrap.appendChild(img);
      } else {
        mediaWrap.appendChild(createFallbackTile(report.topic));
      }

      const badges = el(
        "div",
        { class: "report-card-badges" },
        el("span", { class: `mode-badge mode-${report.mode}` }, modeLabel(report.mode)),
        report.has_insights
          ? el("span", { class: "insights-chip" }, "AI insights")
          : null
      );

      const statsRow = el(
        "div",
        { class: "report-card-stats" },
        el("span", null, `${fmtNumber(report.findings_count ?? 0)} findings`),
        el("span", { class: "sep", "aria-hidden": "true" }, "·"),
        el("span", null, `${fmtNumber(report.sources_count ?? 0)} sources`),
        report.generated_at
          ? el("span", { class: "report-card-date" }, fmtDate(report.generated_at))
          : null
      );

      let footerAction;
      if (isConfirming) {
        footerAction = el(
          "div",
          { class: "delete-confirm", role: "group", "aria-label": "Confirm delete" },
          el("span", { class: "delete-confirm-label" }, "Delete?"),
          el(
            "button",
            {
              type: "button",
              class: "btn-inline btn-inline-danger",
              onClick: (evt) => {
                evt.preventDefault();
                evt.stopPropagation();
                handleDelete(report);
              },
            },
            "Confirm"
          ),
          el(
            "button",
            {
              type: "button",
              class: "btn-inline",
              onClick: (evt) => {
                evt.preventDefault();
                evt.stopPropagation();
                confirmingDeleteKey = null;
                renderLibrary();
              },
            },
            "Cancel"
          )
        );
      } else {
        footerAction = el(
          "button",
          {
            type: "button",
            class: "card-delete-btn",
            "aria-label": `Delete ${report.topic} report`,
            title: "Delete report",
            onClick: (evt) => {
              evt.preventDefault();
              evt.stopPropagation();
              confirmingDeleteKey = key;
              renderLibrary();
            },
          },
          createIconSvg("M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14", 14)
        );
      }

      const cardLink = el(
        "a",
        { href, class: "report-card-link" },
        mediaWrap,
        el(
          "div",
          { class: "report-card-body" },
          badges,
          el("h3", { class: "report-card-topic" }, report.topic || report.slug),
          statsRow
        )
      );

      const card = el(
        "article",
        { class: "report-card" },
        cardLink,
        el("div", { class: "report-card-actions" }, footerAction)
      );

      frag.appendChild(card);
    }

    libraryGrid.replaceChildren(frag);
  }

  async function handleDelete(report) {
    try {
      await api.deleteReport(report.mode, report.slug);
      if (unmounted) {
        return;
      }
      allReports = allReports.filter(
        (r) => !(r.mode === report.mode && r.slug === report.slug)
      );
      confirmingDeleteKey = null;
      renderLibrary();
      notifyToast(`Deleted "${report.topic}"`, "info");
    } catch (err) {
      notifyToast(err.message || "Could not delete report.", "error");
    }
  }

  async function loadReports() {
    libraryError = null;
    try {
      const data = await api.reports();
      if (unmounted) {
        return;
      }
      allReports = Array.isArray(data) ? data : [];
      libraryLoaded = true;
      renderLibrary();
    } catch (err) {
      if (unmounted) {
        return;
      }
      libraryLoaded = true;
      libraryError = err.message || "Failed to load saved reports.";
      renderLibrary();
    }
  }

  async function handleSubmit(evt) {
    evt.preventDefault();
    if (submitting) {
      return;
    }
    clearFormError();

    const topic = topicInput.value.trim();
    if (!topic) {
      showFormError("Enter a biomedical topic to research.");
      topicInput.focus();
      return;
    }
    if (topic.length > 200) {
      showFormError("Topic must be 200 characters or fewer.");
      topicInput.focus();
      return;
    }
    if (sectionsList.length > 0 && selectedSections.size === 0) {
      showFormError("Select at least one section in Customize.");
      if (!customizeOpen) {
        customizeOpen = true;
        customizeToggleBtn.setAttribute("aria-expanded", "true");
        customizePanel.classList.remove("hidden");
      }
      return;
    }

    const payload = {
      topic,
      mode,
      sections:
        sectionsList.length > 0 && selectedSections.size < sectionsList.length
          ? Array.from(selectedSections)
          : sectionsList.length > 0
            ? Array.from(selectedSections)
            : null,
      categories:
        mode === "medical" && categoriesList.length > 0
          ? Array.from(selectedCategories)
          : null,
      use_llm: !llmSwitchInput.disabled && llmSwitchInput.checked,
      enrich: enrichEnabled,
    };

    submitting = true;
    submitBtn.disabled = true;
    submitBtn.querySelector(".btn-label").textContent = "Starting…";

    try {
      const res = await api.createReport(payload);
      if (unmounted) {
        return;
      }
      try {
        sessionStorage.setItem("aims:lastRunRequest", JSON.stringify(payload));
        if (res && res.id) {
          sessionStorage.setItem(`aims:run:${res.id}`, JSON.stringify(payload));
        }
      } catch (_e) {
        // Ignore sessionStorage errors.
      }
      window.location.hash = `#/run/${encodeURIComponent(res.id)}`;
    } catch (err) {
      if (unmounted) {
        return;
      }
      showFormError(err.message || "Could not start report generation.");
      submitting = false;
      submitBtn.disabled = false;
      submitBtn.querySelector(".btn-label").textContent = "Generate report";
    }
  }

  // Initial sync & fetches
  syncProviderState(getActiveProvider());
  const unsubProvider = onProviderChange(syncProviderState);

  loadSections(mode);
  loadCategories();
  loadReports();

  return () => {
    unmounted = true;
    unsubProvider();
  };
}
