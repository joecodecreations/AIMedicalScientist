/**
 * AIMS SPA entry point — hash router, theme manager, global toasts, and provider switcher.
 */

import { mount as mountHome } from "./home.js";
import { mount as mountStatus } from "./status.js";
import { initProviderSwitcher } from "./providers.js";
import { el } from "./util.js";

const THEME_STORAGE_KEY = "aims-theme";
let currentCleanup = null;
let routeSequence = 0;

/**
 * Determine the effective theme ("dark" or "light").
 * @returns {"dark" | "light"}
 */
export function getTheme() {
  const attr = document.documentElement.getAttribute("data-theme");
  if (attr === "light" || attr === "dark") {
    return attr;
  }
  if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
    return "light";
  }
  return "dark";
}

/**
 * Apply and persist the chosen color theme.
 * @param {"dark" | "light"} theme
 */
export function setTheme(theme) {
  const next = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try {
    localStorage.setItem(THEME_STORAGE_KEY, next);
  } catch (_e) {
    // Ignore storage errors in restricted webviews.
  }
  updateThemeButton();
}

function updateThemeButton() {
  const btn = document.getElementById("theme-toggle");
  if (!btn) {
    return;
  }
  const active = getTheme();
  const nextLabel = active === "dark" ? "Switch to light theme" : "Switch to dark theme";
  btn.setAttribute("aria-label", nextLabel);
  btn.setAttribute("title", nextLabel);
  btn.dataset.themeActive = active;
}

/**
 * Show a brief non-blocking toast notification.
 * @param {string} message
 * @param {"info" | "success" | "error"} [tone]
 */
export function showToast(message, tone = "info") {
  const region = document.getElementById("toast-region");
  if (!region || !message) {
    return;
  }

  const toast = el(
    "div",
    { class: `toast toast-${tone}`, role: tone === "error" ? "alert" : "status" },
    el("span", { class: "toast-dot", "aria-hidden": "true" }),
    el("span", { class: "toast-msg" }, message)
  );

  region.appendChild(toast);

  // Limit stacked toasts
  while (region.children.length > 4) {
    region.firstElementChild?.remove();
  }

  requestAnimationFrame(() => {
    toast.classList.add("is-visible");
  });

  window.setTimeout(() => {
    toast.classList.remove("is-visible");
    window.setTimeout(() => {
      toast.remove();
    }, 260);
  }, 3600);
}

/**
 * Navigate to a hash route (e.g. "#/", "#/run/123", "#/report/medical/migraine").
 * @param {string} hash
 */
export function navigate(hash) {
  const target = hash.startsWith("#") ? hash : `#${hash}`;
  if (window.location.hash === target) {
    handleRoute();
  } else {
    window.location.hash = target;
  }
}

function parseRoute(rawHash) {
  const hash = (rawHash || "#/").replace(/^#/, "");

  // Handle #/#library or #/library shortcut
  if (hash === "" || hash === "/" || hash === "/#library" || hash === "/library") {
    return {
      name: "home",
      params: { scrollToLibrary: hash.includes("library") },
    };
  }

  const [pathPart, queryPart = ""] = hash.split("?");
  const query = new URLSearchParams(queryPart);
  const segments = pathPart.split("/").filter(Boolean);

  if (segments[0] === "run" && segments[1]) {
    return {
      name: "status",
      params: { jobId: decodeURIComponent(segments[1]) },
    };
  }

  if (segments[0] === "report" && segments[1] && segments[2]) {
    return {
      name: "report",
      params: {
        mode: decodeURIComponent(segments[1]),
        slug: decodeURIComponent(segments[2]),
        openChat: query.get("chat") === "1",
      },
    };
  }

  return { name: "home", params: { scrollToLibrary: false } };
}

function updateNavActive(route) {
  const navLinks = document.querySelectorAll(".topbar-nav .nav-link");
  navLinks.forEach((link) => {
    const key = link.dataset.nav;
    let isActive = false;
    if (route.name === "home") {
      isActive = route.params.scrollToLibrary ? key === "library" : key === "home";
    }
    link.classList.toggle("is-active", isActive);
    if (isActive) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  });
}

function focusViewHeading(container) {
  requestAnimationFrame(() => {
    const h1 = container.querySelector("h1");
    if (h1) {
      if (!h1.hasAttribute("tabindex")) {
        h1.setAttribute("tabindex", "-1");
      }
      h1.focus({ preventScroll: true });
    } else {
      container.focus({ preventScroll: true });
    }
  });
}

function renderReportLoadError(container, message) {
  const card = el(
    "section",
    { class: "route-error-view" },
    el(
      "div",
      { class: "surface-card route-error-card" },
      el("h1", { class: "route-error-title" }, "Unable to load report view"),
      el("p", { class: "route-error-desc" }, message),
      el(
        "div",
        { class: "route-error-actions" },
        el(
          "a",
          { href: "#/", class: "btn btn-primary" },
          "Back to home"
        )
      )
    )
  );
  container.replaceChildren(card);
}

async function handleRoute() {
  const mainEl = document.getElementById("app-main");
  if (!mainEl) {
    return;
  }

  const seq = ++routeSequence;
  const route = parseRoute(window.location.hash);

  if (typeof currentCleanup === "function") {
    try {
      currentCleanup();
    } catch (_err) {
      // Ignore cleanup errors from previous view.
    }
    currentCleanup = null;
  }

  updateNavActive(route);

  if (!route.params?.scrollToLibrary) {
    window.scrollTo({ top: 0, behavior: "instant" });
  }

  if (route.name === "home") {
    document.title = "AIMS — AI Medical Scientist";
    currentCleanup = mountHome(mainEl, route.params);
    if (!route.params.scrollToLibrary) {
      focusViewHeading(mainEl);
    }
    return;
  }

  if (route.name === "status") {
    document.title = "Generating Report — AIMS";
    currentCleanup = mountStatus(mainEl, route.params);
    focusViewHeading(mainEl);
    return;
  }

  if (route.name === "report") {
    const { mode, slug } = route.params;
    document.title = `${slug.replace(/-/g, " ")} — AIMS Report`;
    mainEl.replaceChildren(
      el(
        "div",
        { class: "view-loading", role: "status" },
        el("div", { class: "spinner-ring", "aria-hidden": "true" }),
        el("p", null, "Loading report…")
      )
    );

    try {
      const mod = await import("./report.js");
      if (seq !== routeSequence) {
        return;
      }
      if (typeof mod.mountReport !== "function") {
        throw new Error("Report viewer module is missing mountReport().");
      }
      const cleanup = await mod.mountReport(mainEl, {
        mode,
        slug,
        openChat: route.params.openChat,
      });
      if (seq !== routeSequence) {
        if (typeof cleanup === "function") {
          cleanup();
        }
        return;
      }
      currentCleanup = typeof cleanup === "function" ? cleanup : null;
      focusViewHeading(mainEl);
    } catch (err) {
      if (seq !== routeSequence) {
        return;
      }
      renderReportLoadError(
        mainEl,
        err?.message || "The report viewer module could not be loaded."
      );
      focusViewHeading(mainEl);
    }
  }
}

function bootstrap() {
  updateThemeButton();

  const themeBtn = document.getElementById("theme-toggle");
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = getTheme() === "dark" ? "light" : "dark";
      setTheme(next);
    });
  }

  if (window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", () => {
        if (!document.documentElement.hasAttribute("data-theme")) {
          updateThemeButton();
        }
      });
    }
  }

  window.addEventListener("aims:toast", (evt) => {
    const detail = evt.detail || {};
    if (detail.message) {
      showToast(detail.message, detail.tone || "info");
    }
  });

  const switcherMount = document.getElementById("provider-switcher");
  if (switcherMount) {
    initProviderSwitcher(switcherMount);
  }

  window.addEventListener("hashchange", handleRoute);
  handleRoute();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", bootstrap, { once: true });
} else {
  bootstrap();
}
