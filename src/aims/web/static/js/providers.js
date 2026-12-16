/**
 * AI Provider Switcher — pill button + accessible popover backed by /api/providers.
 */

import { api } from "./api.js";
import { el } from "./util.js";

const GROUP_ORDER = [
  { kind: "subscription", label: "Subscriptions" },
  { kind: "api", label: "API keys" },
  { kind: "offline", label: "Offline" },
];

let activeProvider = null;
let providerOptions = [];
const listeners = new Set();

function notifyToast(message, tone = "info") {
  window.dispatchEvent(
    new CustomEvent("aims:toast", { detail: { message, tone } })
  );
}

function notifyListeners() {
  for (const cb of listeners) {
    try {
      cb(activeProvider);
    } catch (_err) {
      // Keep other subscribers unaffected.
    }
  }
}

export function getActiveProvider() {
  return activeProvider;
}

export function onProviderChange(cb) {
  if (typeof cb !== "function") {
    return () => {};
  }
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

function isOnlineProvider(provider) {
  return Boolean(provider && provider.id && provider.id !== "none");
}

function createChevronSvg() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "14");
  svg.setAttribute("height", "14");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("provider-chevron");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M4 6l4 4 4-4");
  svg.appendChild(path);
  return svg;
}

function createCheckSvg() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "15");
  svg.setAttribute("height", "15");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M3.2 8.4l3.1 3.1 6.5-6.6");
  svg.appendChild(path);
  return svg;
}

/**
 * Mount the AI provider switcher into the given element.
 * @param {HTMLElement} mountEl
 */
export function initProviderSwitcher(mountEl) {
  if (!mountEl) {
    return () => {};
  }

  let isOpen = false;
  let isSaving = false;
  let loadError = null;

  const dotEl = el("span", { class: "provider-dot", "aria-hidden": "true" });
  const labelEl = el("span", { class: "provider-pill-label" }, "Loading AI…");
  const modelEl = el("span", { class: "provider-pill-model" });
  const chevronEl = createChevronSvg();

  const triggerBtn = el(
    "button",
    {
      type: "button",
      class: "provider-pill",
      "aria-haspopup": "dialog",
      "aria-expanded": "false",
      "aria-label": "Select AI provider",
    },
    dotEl,
    el("span", { class: "provider-pill-text" }, labelEl, modelEl),
    chevronEl
  );

  const popoverEl = el("div", {
    class: "provider-popover hidden",
    role: "dialog",
    "aria-label": "AI provider selection",
    tabindex: "-1",
  });

  const wrapper = el("div", { class: "provider-switcher" }, triggerBtn, popoverEl);
  mountEl.replaceChildren(wrapper);

  function renderPill() {
    if (!activeProvider) {
      triggerBtn.dataset.state = "loading";
      labelEl.textContent = loadError ? "AI unavailable" : "Loading AI…";
      modelEl.textContent = "";
      modelEl.hidden = true;
      return;
    }

    const online = isOnlineProvider(activeProvider);
    triggerBtn.dataset.state = online ? "active" : "offline";
    labelEl.textContent = activeProvider.label || (online ? activeProvider.id : "Offline");

    if (online && activeProvider.model) {
      modelEl.textContent = activeProvider.model;
      modelEl.hidden = false;
    } else {
      modelEl.textContent = "";
      modelEl.hidden = true;
    }
  }

  function getFocusableOptions() {
    return Array.from(
      popoverEl.querySelectorAll("button.provider-option:not(:disabled)")
    );
  }

  function renderPopover() {
    const header = el(
      "div",
      { class: "provider-popover-head" },
      el("span", { class: "provider-popover-title" }, "AI Synthesis Provider"),
      el(
        "span",
        { class: "provider-popover-sub" },
        "Applies to new reports and report chat"
      )
    );

    if (loadError && providerOptions.length === 0) {
      const retryBtn = el(
        "button",
        {
          type: "button",
          class: "btn btn-secondary btn-sm",
          onClick: () => loadProviders(),
        },
        "Retry"
      );
      popoverEl.replaceChildren(
        header,
        el(
          "div",
          { class: "provider-popover-empty" },
          el("p", null, loadError),
          retryBtn
        )
      );
      return;
    }

    const body = el("div", { class: "provider-groups" });
    const usedKinds = new Set();

    const groupsToRender = [...GROUP_ORDER];
    for (const opt of providerOptions) {
      if (opt.kind && !GROUP_ORDER.some((g) => g.kind === opt.kind) && !usedKinds.has(opt.kind)) {
        usedKinds.add(opt.kind);
        groupsToRender.push({ kind: opt.kind, label: opt.kind });
      }
    }

    for (const group of groupsToRender) {
      const items = providerOptions.filter((opt) => opt.kind === group.kind);
      if (items.length === 0) {
        continue;
      }

      const list = el("div", {
        class: "provider-group-list",
        role: "group",
        "aria-label": group.label,
      });

      for (const opt of items) {
        const isActive = Boolean(
          opt.active || (activeProvider && activeProvider.id === opt.id)
        );
        const disabled = !opt.available || isSaving;

        const titleRow = el(
          "span",
          { class: "provider-option-top" },
          el("span", { class: "provider-option-label" }, opt.label || opt.id),
          opt.default_model && opt.id !== "none"
            ? el("span", { class: "provider-option-model" }, opt.default_model)
            : null
        );

        const detailText = opt.detail || (opt.available ? "Ready" : "Unavailable");
        const detailRow = el(
          "span",
          { class: "provider-option-detail" },
          detailText
        );

        const statusBadge = isActive
          ? el("span", { class: "provider-option-check", "aria-label": "Active" }, createCheckSvg())
          : !opt.available
            ? el("span", { class: "provider-option-unavail" }, "Unavailable")
            : null;

        const btn = el(
          "button",
          {
            type: "button",
            class: `provider-option${isActive ? " is-active" : ""}${!opt.available ? " is-unavailable" : ""}`,
            disabled,
            "aria-disabled": !opt.available ? "true" : null,
            "aria-current": isActive ? "true" : null,
            dataset: { providerId: opt.id },
            onClick: () => selectProvider(opt),
          },
          el("span", { class: "provider-option-main" }, titleRow, detailRow),
          statusBadge
        );

        list.appendChild(btn);
      }

      body.appendChild(
        el(
          "div",
          { class: "provider-group" },
          el("div", { class: "provider-group-label" }, group.label),
          list
        )
      );
    }

    popoverEl.replaceChildren(header, body);
  }

  async function selectProvider(opt) {
    if (!opt || !opt.available || isSaving) {
      return;
    }
    if (activeProvider && activeProvider.id === opt.id) {
      closePopover(true);
      return;
    }

    isSaving = true;
    renderPopover();
    try {
      const data = await api.setProvider(opt.id, opt.default_model || null);
      applyProviderData(data);
      const label = activeProvider?.label || opt.label || opt.id;
      const modelSuffix =
        activeProvider?.model && activeProvider.id !== "none"
          ? ` (${activeProvider.model})`
          : "";
      notifyToast(`Switched AI provider to ${label}${modelSuffix}`, "success");
      closePopover(true);
    } catch (err) {
      notifyToast(err.message || "Could not switch AI provider.", "error");
    } finally {
      isSaving = false;
      renderPill();
      renderPopover();
    }
  }

  function applyProviderData(data) {
    if (!data || typeof data !== "object") {
      return;
    }
    activeProvider = data.active || null;
    providerOptions = Array.isArray(data.options) ? data.options : [];
    loadError = null;
    renderPill();
    renderPopover();
    notifyListeners();
  }

  async function loadProviders() {
    try {
      const data = await api.providers();
      applyProviderData(data);
    } catch (err) {
      loadError = err.message || "Failed to load AI providers.";
      renderPill();
      renderPopover();
    }
  }

  function openPopover() {
    if (isOpen) {
      return;
    }
    isOpen = true;
    triggerBtn.setAttribute("aria-expanded", "true");
    popoverEl.classList.remove("hidden");
    renderPopover();

    // Refresh provider availability in background when opened
    loadProviders();

    requestAnimationFrame(() => {
      const focusables = getFocusableOptions();
      const activeBtn = focusables.find((b) => b.classList.contains("is-active"));
      if (activeBtn) {
        activeBtn.focus();
      } else if (focusables.length > 0) {
        focusables[0].focus();
      } else {
        popoverEl.focus();
      }
    });
  }

  function closePopover(returnFocus = false) {
    if (!isOpen) {
      return;
    }
    isOpen = false;
    triggerBtn.setAttribute("aria-expanded", "false");
    popoverEl.classList.add("hidden");
    if (returnFocus) {
      triggerBtn.focus();
    }
  }

  triggerBtn.addEventListener("click", (evt) => {
    evt.stopPropagation();
    if (isOpen) {
      closePopover(false);
    } else {
      openPopover();
    }
  });

  function onDocumentClick(evt) {
    if (isOpen && !wrapper.contains(evt.target)) {
      closePopover(false);
    }
  }

  function onKeyDown(evt) {
    if (!isOpen) {
      return;
    }
    if (evt.key === "Escape") {
      evt.preventDefault();
      closePopover(true);
      return;
    }

    const focusables = getFocusableOptions();
    if (focusables.length === 0) {
      if (evt.key === "Tab") {
        evt.preventDefault();
      }
      return;
    }

    const idx = focusables.indexOf(document.activeElement);

    if (evt.key === "ArrowDown") {
      evt.preventDefault();
      const next = idx < 0 ? 0 : (idx + 1) % focusables.length;
      focusables[next].focus();
    } else if (evt.key === "ArrowUp") {
      evt.preventDefault();
      const prev = idx <= 0 ? focusables.length - 1 : idx - 1;
      focusables[prev].focus();
    } else if (evt.key === "Home") {
      evt.preventDefault();
      focusables[0].focus();
    } else if (evt.key === "End") {
      evt.preventDefault();
      focusables[focusables.length - 1].focus();
    } else if (evt.key === "Tab") {
      // Focus trap inside popover
      evt.preventDefault();
      if (evt.shiftKey) {
        const prev = idx <= 0 ? focusables.length - 1 : idx - 1;
        focusables[prev].focus();
      } else {
        const next = idx < 0 ? 0 : (idx + 1) % focusables.length;
        focusables[next].focus();
      }
    }
  }

  document.addEventListener("click", onDocumentClick);
  document.addEventListener("keydown", onKeyDown);

  renderPill();
  loadProviders();

  return () => {
    document.removeEventListener("click", onDocumentClick);
    document.removeEventListener("keydown", onKeyDown);
  };
}
