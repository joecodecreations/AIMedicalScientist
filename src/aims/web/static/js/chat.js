/**
 * Per-report AI chat slide-over panel for AIMS.
 * Vanilla ES module; DOM APIs only (never innerHTML).
 */

import { api } from "./api.js";
import { el, renderMarkdown } from "./util.js";

// Matches inline citation tokens like [PMID:12345], [NCT01234567], [PMC12345], [OPENFDA:...], etc.
const INLINE_CITE_RE = /\[((?:PMID|PMC|NCT|OPENFDA|PUBCHEM|EPMC|EUROPEPMC|OPENTARGETS|FAERS|WIKI|WIKIPEDIA|DRUG|CHEMBL)[\w:./-]*)\]/gi;

function buildStarterQuestions(report) {
  const questions = [
    "What are the key takeaways?",
    "What is still uncertain?",
  ];

  const hasTreatments = (report?.sections || []).some(
    (s) =>
      s.key?.includes("treatment") ||
      s.key?.includes("therap") ||
      (s.findings || []).some((f) => f.category)
  );
  const hasTrials = Array.isArray(report?.trials) && report.trials.length > 0;
  const hasGenes = Array.isArray(report?.gene_associations) && report.gene_associations.length > 0;
  const hasAdverse = Array.isArray(report?.adverse_events) && report.adverse_events.length > 0;
  const hasDrugs = Array.isArray(report?.known_drugs) && report.known_drugs.length > 0;

  if (hasTreatments) {
    questions.push("Summarise the treatment options and their evidence");
  } else if (hasDrugs) {
    questions.push("Which drugs have the strongest clinical evidence?");
  } else if (hasGenes) {
    questions.push("What are the strongest gene and target associations?");
  } else {
    questions.push("Which findings have the strongest established evidence?");
  }

  if (hasTrials) {
    questions.push("Which trials are recruiting?");
  } else if (hasAdverse) {
    questions.push("What adverse events appear most often in FAERS?");
  } else {
    questions.push("What open questions should researchers investigate next?");
  }

  return questions.slice(0, 4);
}

/**
 * Walk a rendered markdown fragment and turn inline citation tokens into clickable chips.
 */
function upgradeInlineCitations(fragment, report, onCitationClick) {
  const sources = report?.sources || {};
  const walker = document.createTreeWalker(fragment, NodeFilter.SHOW_TEXT, null);
  const textNodes = [];
  let node;
  while ((node = walker.nextNode())) {
    if (node.parentElement && (node.parentElement.tagName === "CODE" || node.parentElement.tagName === "A")) {
      continue;
    }
    if (node.nodeValue && node.nodeValue.includes("[")) {
      textNodes.push(node);
    }
  }

  for (const tn of textNodes) {
    const text = tn.nodeValue;
    INLINE_CITE_RE.lastIndex = 0;
    let match;
    let lastIndex = 0;
    let replaced = false;
    const out = document.createDocumentFragment();

    while ((match = INLINE_CITE_RE.exec(text)) !== null) {
      const tokenId = match[1];
      // Resolve exact or case-insensitive key in report.sources if available
      let resolvedId = tokenId;
      if (!sources[resolvedId]) {
        const upper = tokenId.toUpperCase();
        const foundKey = Object.keys(sources).find((k) => k.toUpperCase() === upper);
        if (foundKey) resolvedId = foundKey;
      }

      if (match.index > lastIndex) {
        out.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }

      const chip = el(
        "button",
        {
          type: "button",
          class: "rp-cite-chip rp-chat-inline-cite",
          "aria-label": `Inspect citation ${resolvedId}`,
          onclick: (e) => {
            e.stopPropagation();
            if (typeof onCitationClick === "function") {
              onCitationClick(resolvedId, chip);
            }
          },
        },
        resolvedId
      );
      out.appendChild(chip);
      lastIndex = INLINE_CITE_RE.lastIndex;
      replaced = true;
    }

    if (replaced) {
      if (lastIndex < text.length) {
        out.appendChild(document.createTextNode(text.slice(lastIndex)));
      }
      tn.parentNode.replaceChild(out, tn);
    }
  }
}

/**
 * Create the per-report AI chat slide-over panel.
 * @param {{ mode: string, slug: string, getReport: () => any, onCitationClick?: (sourceId: string, anchorEl: HTMLElement) => void }} opts
 * @returns {{ open: () => void, close: () => void, toggle: () => void, destroy: () => void, element: HTMLElement }}
 */
export function createChat({ mode, slug, getReport, onCitationClick }) {
  let isOpen = false;
  let loaded = false;
  let loadingHistory = false;
  let sending = false;
  let confirmingClear = false;
  let messages = [];
  let activeProvider = null;
  let lastTriggerEl = null;
  let thinkingTimer = null;
  let destroyed = false;

  const providerBadge = el("span", { class: "rp-chat-provider" }, "");

  const clearBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-ghost rp-chat-clear-btn",
      "aria-label": "Clear chat history",
      onclick: () => {
        if (messages.length === 0 || sending) return;
        confirmingClear = true;
        renderClearControls();
      },
    },
    "Clear"
  );

  const clearConfirmWrap = el("div", { class: "rp-chat-clear-confirm", hidden: true });

  const closeBtn = el(
    "button",
    {
      type: "button",
      class: "rp-btn-ghost rp-chat-close-btn",
      "aria-label": "Close chat panel",
      onclick: () => close(),
    },
    "×"
  );

  const header = el(
    "div",
    { class: "rp-chat-header" },
    el(
      "div",
      { class: "rp-chat-header-info" },
      el("h2", { class: "rp-chat-title", id: "rp-chat-heading" }, "Ask about this report"),
      providerBadge
    ),
    el("div", { class: "rp-chat-header-actions" }, clearBtn, clearConfirmWrap, closeBtn)
  );

  const messagesEl = el("div", {
    class: "rp-chat-messages",
    role: "log",
    "aria-live": "polite",
    "aria-relevant": "additions",
  });

  const errorBanner = el("div", { class: "rp-chat-error", role: "alert", hidden: true });

  const textarea = el("textarea", {
    class: "rp-chat-input",
    rows: "2",
    placeholder: "Ask a question about this report…",
    "aria-label": "Ask a question about this report",
    maxlength: "2000",
  });

  const sendBtn = el(
    "button",
    {
      type: "submit",
      class: "rp-btn-primary rp-chat-send-btn",
      disabled: true,
    },
    "Send"
  );

  const composerForm = el(
    "form",
    {
      class: "rp-chat-composer",
      onsubmit: (e) => {
        e.preventDefault();
        submitQuestion(textarea.value);
      },
    },
    textarea,
    sendBtn
  );

  const standingNote = el(
    "p",
    { class: "rp-chat-disclaimer" },
    "Answers come only from this report's sources. Not medical advice."
  );

  const footer = el("div", { class: "rp-chat-footer" }, errorBanner, composerForm, standingNote);

  const panel = el(
    "aside",
    {
      class: "rp-chat-panel",
      role: "dialog",
      "aria-modal": "true",
      "aria-labelledby": "rp-chat-heading",
      hidden: true,
    },
    header,
    messagesEl,
    footer
  );

  const backdrop = el("div", {
    class: "rp-chat-backdrop",
    hidden: true,
    onclick: () => close(),
  });

  const root = el("div", { class: "rp-chat-root" }, backdrop, panel);

  function updateSendState() {
    sendBtn.disabled = sending || !textarea.value.trim();
    textarea.disabled = sending;
  }

  function autoResizeTextarea() {
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(160, Math.max(44, textarea.scrollHeight))}px`;
  }

  textarea.addEventListener("input", () => {
    autoResizeTextarea();
    updateSendState();
  });

  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!sending && textarea.value.trim()) {
        submitQuestion(textarea.value);
      }
    }
  });

  function renderProviderLabel() {
    if (activeProvider && activeProvider.label) {
      const text = activeProvider.model
        ? `${activeProvider.label} · ${activeProvider.model}`
        : activeProvider.label;
      providerBadge.textContent = text;
      providerBadge.classList.remove("is-offline");
    } else if (loaded) {
      providerBadge.textContent = "No AI provider active";
      providerBadge.classList.add("is-offline");
    } else {
      providerBadge.textContent = "";
    }
  }

  function renderClearControls() {
    clearConfirmWrap.textContent = "";
    if (confirmingClear) {
      clearBtn.hidden = true;
      clearConfirmWrap.hidden = false;
      clearConfirmWrap.appendChild(el("span", { class: "rp-chat-confirm-label" }, "Clear?"));
      clearConfirmWrap.appendChild(
        el(
          "button",
          {
            type: "button",
            class: "rp-btn-danger-sm",
            onclick: async () => {
              confirmingClear = false;
              renderClearControls();
              try {
                await api.chatClear(mode, slug);
                messages = [];
                hideError();
                renderMessages();
              } catch (err) {
                showError(err?.message || "Failed to clear chat history.", null);
              }
            },
          },
          "Yes"
        )
      );
      clearConfirmWrap.appendChild(
        el(
          "button",
          {
            type: "button",
            class: "rp-btn-ghost-sm",
            onclick: () => {
              confirmingClear = false;
              renderClearControls();
            },
          },
          "Cancel"
        )
      );
    } else {
      clearConfirmWrap.hidden = true;
      clearBtn.hidden = messages.length === 0;
      clearBtn.disabled = sending;
    }
  }

  function hideError() {
    errorBanner.hidden = true;
    errorBanner.textContent = "";
  }

  function showError(message, retryQuestion) {
    errorBanner.textContent = "";
    errorBanner.appendChild(el("span", { class: "rp-chat-error-text" }, message));
    if (retryQuestion) {
      errorBanner.appendChild(
        el(
          "button",
          {
            type: "button",
            class: "rp-btn-ghost-sm rp-chat-retry-btn",
            onclick: () => {
              hideError();
              submitQuestion(retryQuestion);
            },
          },
          "Retry"
        )
      );
    }
    errorBanner.hidden = false;
  }

  function scrollToBottom() {
    requestAnimationFrame(() => {
      messagesEl.scrollTop = messagesEl.scrollHeight;
    });
  }

  function renderMessageBubble(msg, isLastAssistant) {
    const isUser = msg.role === "user";
    const report = typeof getReport === "function" ? getReport() : null;
    const sources = report?.sources || {};

    const bodyEl = el("div", { class: "rp-chat-bubble-body" });
    if (isUser) {
      bodyEl.textContent = msg.content || "";
    } else {
      const frag = renderMarkdown(msg.content || "");
      upgradeInlineCitations(frag, report, onCitationClick);
      bodyEl.appendChild(frag);
    }

    const sourceIds = Array.isArray(msg.source_ids) ? msg.source_ids : [];
    let sourcesRow = null;
    if (!isUser && sourceIds.length > 0) {
      sourcesRow = el(
        "div",
        { class: "rp-chat-sources" },
        el("span", { class: "rp-chat-sources-label" }, "Sources:"),
        ...sourceIds.map((sid) => {
          const src = sources[sid];
          const label = src?.title ? `${sid}` : sid;
          const chip = el(
            "button",
            {
              type: "button",
              class: "rp-cite-chip",
              title: src?.title || sid,
              onclick: (e) => {
                e.stopPropagation();
                if (typeof onCitationClick === "function") {
                  onCitationClick(sid, chip);
                }
              },
            },
            label
          );
          return chip;
        })
      );
    }

    let followupsRow = null;
    const followups = Array.isArray(msg.followups) ? msg.followups : [];
    if (!isUser && isLastAssistant && followups.length > 0 && !sending) {
      followupsRow = el(
        "div",
        { class: "rp-chat-followups" },
        ...followups.slice(0, 3).map((q) =>
          el(
            "button",
            {
              type: "button",
              class: "rp-chat-followup-btn",
              onclick: () => submitQuestion(q),
            },
            q
          )
        )
      );
    }

    const meta = !isUser && msg.provider
      ? el("div", { class: "rp-chat-meta" }, msg.provider)
      : null;

    return el(
      "div",
      { class: `rp-chat-turn ${isUser ? "is-user" : "is-assistant"}` },
      el("div", { class: "rp-chat-bubble" }, bodyEl, sourcesRow, meta),
      followupsRow
    );
  }

  function renderThinkingIndicator() {
    const startTs = Date.now();
    const elapsedSpan = el("span", { class: "rp-chat-elapsed" }, "0s");
    const box = el(
      "div",
      { class: "rp-chat-turn is-assistant is-thinking" },
      el(
        "div",
        { class: "rp-chat-bubble rp-chat-thinking-bubble" },
        el(
          "div",
          { class: "rp-chat-thinking-row" },
          el(
            "span",
            { class: "rp-thinking-dots", "aria-hidden": "true" },
            el("span"),
            el("span"),
            el("span")
          ),
          el("span", { class: "rp-chat-thinking-label" }, "Thinking… "),
          elapsedSpan
        ),
        el(
          "div",
          { class: "rp-chat-thinking-note" },
          "Subscription models can take a minute"
        )
      )
    );

    if (thinkingTimer) clearInterval(thinkingTimer);
    thinkingTimer = setInterval(() => {
      const secs = Math.floor((Date.now() - startTs) / 1000);
      elapsedSpan.textContent = `${secs}s`;
    }, 1000);

    return box;
  }

  function renderMessages() {
    if (thinkingTimer) {
      clearInterval(thinkingTimer);
      thinkingTimer = null;
    }
    messagesEl.textContent = "";

    if (loadingHistory) {
      messagesEl.appendChild(
        el("div", { class: "rp-chat-loading" }, "Loading conversation…")
      );
      renderClearControls();
      return;
    }

    if (messages.length === 0 && !sending) {
      const report = typeof getReport === "function" ? getReport() : null;
      const starters = buildStarterQuestions(report);
      messagesEl.appendChild(
        el(
          "div",
          { class: "rp-chat-starter" },
          el(
            "p",
            { class: "rp-chat-starter-intro" },
            "Ask a question grounded in this report's findings, trials, and cited literature."
          ),
          el(
            "div",
            { class: "rp-chat-starter-grid" },
            ...starters.map((q) =>
              el(
                "button",
                {
                  type: "button",
                  class: "rp-chat-starter-btn",
                  onclick: () => submitQuestion(q),
                },
                q
              )
            )
          )
        )
      );
      renderClearControls();
      return;
    }

    let lastAssistantIdx = -1;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "assistant") {
        lastAssistantIdx = i;
        break;
      }
    }

    messages.forEach((msg, idx) => {
      messagesEl.appendChild(renderMessageBubble(msg, idx === lastAssistantIdx));
    });

    if (sending) {
      messagesEl.appendChild(renderThinkingIndicator());
    }

    renderClearControls();
    scrollToBottom();
  }

  async function loadHistory() {
    if (loaded || loadingHistory) return;
    loadingHistory = true;
    renderMessages();
    try {
      const data = await api.chatHistory(mode, slug);
      if (destroyed) return;
      messages = Array.isArray(data?.messages) ? data.messages : [];
      activeProvider = data?.provider || null;
      loaded = true;
    } catch (err) {
      if (destroyed) return;
      showError(err?.message || "Could not load chat history.", null);
    } finally {
      loadingHistory = false;
      if (!destroyed) {
        renderProviderLabel();
        renderMessages();
      }
    }
  }

  async function submitQuestion(rawText) {
    const question = String(rawText || "").trim();
    if (!question || sending) return;

    hideError();
    confirmingClear = false;
    sending = true;
    textarea.value = "";
    autoResizeTextarea();
    updateSendState();

    const optimisticUser = {
      role: "user",
      content: question,
      source_ids: [],
      followups: [],
      created_at: new Date().toISOString(),
    };
    messages = [...messages, optimisticUser];
    renderMessages();

    try {
      const res = await api.chatAsk(mode, slug, question);
      if (destroyed) return;
      // Replace optimistic user message with server turn(s)
      const base = messages.slice(0, -1);
      if (res?.user) base.push(res.user);
      else base.push(optimisticUser);
      if (res?.assistant) base.push(res.assistant);
      messages = base;
    } catch (err) {
      if (destroyed) return;
      // Roll back optimistic user bubble so user can retry cleanly
      messages = messages.slice(0, -1);
      if (err && err.status === 409) {
        showError(
          "No AI provider is active. Pick one using the AI switcher in the top bar, then try again.",
          question
        );
      } else {
        showError(
          err?.message || "The AI provider could not complete this request.",
          question
        );
      }
    } finally {
      sending = false;
      if (!destroyed) {
        updateSendState();
        renderMessages();
        if (isOpen) textarea.focus();
      }
    }
  }

  function onGlobalKeyDown(e) {
    if (!isOpen) return;
    if (e.key === "Escape") {
      // If a citation popover is open, let it close first
      if (document.querySelector(".rp-cite-popover:not([hidden])")) return;
      e.preventDefault();
      close();
    }
  }

  window.addEventListener("keydown", onGlobalKeyDown);

  function open() {
    if (destroyed || isOpen) return;
    lastTriggerEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    isOpen = true;
    backdrop.hidden = false;
    panel.hidden = false;
    requestAnimationFrame(() => {
      root.classList.add("is-open");
    });
    loadHistory();
    requestAnimationFrame(() => {
      textarea.focus();
    });
  }

  function close() {
    if (!isOpen) return;
    isOpen = false;
    confirmingClear = false;
    renderClearControls();
    root.classList.remove("is-open");
    setTimeout(() => {
      if (!isOpen) {
        backdrop.hidden = true;
        panel.hidden = true;
      }
    }, 200);
    if (lastTriggerEl && typeof lastTriggerEl.focus === "function") {
      lastTriggerEl.focus();
    }
  }

  function toggle() {
    if (isOpen) close();
    else open();
  }

  function destroy() {
    destroyed = true;
    if (thinkingTimer) clearInterval(thinkingTimer);
    window.removeEventListener("keydown", onGlobalKeyDown);
    root.remove();
  }

  return { open, close, toggle, destroy, element: root };
}
