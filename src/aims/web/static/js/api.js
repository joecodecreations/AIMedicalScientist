/**
 * API client for AIMS local web backend (docs/API.md v3 contract).
 */

async function request(path, options = {}) {
  const init = {
    headers: {
      Accept: "application/json",
      ...(options.body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    },
    ...options,
  };

  if (init.body !== undefined && typeof init.body !== "string") {
    init.body = JSON.stringify(init.body);
  }

  let resp;
  try {
    resp = await fetch(path, init);
  } catch (_networkErr) {
    const err = new Error("Unable to reach the local AIMS server.");
    err.status = 0;
    throw err;
  }

  if (resp.status === 204) {
    return null;
  }

  const contentType = resp.headers.get("content-type") || "";
  let payload = null;
  if (contentType.includes("application/json")) {
    payload = await resp.json().catch(() => null);
  } else {
    const text = await resp.text().catch(() => "");
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch (_e) {
        payload = { detail: text };
      }
    }
  }

  if (!resp.ok) {
    let message = `Request failed (${resp.status})`;
    if (payload && typeof payload.detail === "string" && payload.detail.trim()) {
      message = payload.detail;
    } else if (payload && Array.isArray(payload.detail) && payload.detail.length > 0) {
      const first = payload.detail[0];
      if (first && typeof first.msg === "string") {
        message = first.msg;
      }
    }
    const err = new Error(message);
    err.status = resp.status;
    err.payload = payload;
    throw err;
  }

  return payload;
}

const SSE_EVENT_TYPES = [
  "report_started",
  "stage",
  "context_fetched",
  "section_started",
  "sources_fetched",
  "section_done",
  "section_failed",
  "discovery",
  "counter",
  "report_done",
  "done",
  "progress",
];

function encodeSeg(value) {
  return encodeURIComponent(String(value));
}

export const api = {
  health() {
    return request("/api/health");
  },

  sections(mode) {
    return request(`/api/sections?mode=${encodeSeg(mode)}`);
  },

  categories() {
    return request("/api/categories");
  },

  providers() {
    return request("/api/providers");
  },

  setProvider(id, model = null) {
    return request("/api/provider", {
      method: "PUT",
      body: { id, model },
    });
  },

  createReport(body) {
    return request("/api/reports", {
      method: "POST",
      body,
    });
  },

  job(id) {
    return request(`/api/jobs/${encodeSeg(id)}`);
  },

  /**
   * Subscribe to SSE progress events for a report job.
   * @param {string} id
   * @param {(event: Record<string, any>) => void} onEvent
   * @returns {EventSource}
   */
  events(id, onEvent) {
    const es = new EventSource(`/api/reports/${encodeSeg(id)}/events`);

    const dispatch = (fallbackType, evt) => {
      if (!evt || typeof evt.data !== "string" || !evt.data) {
        return;
      }
      let parsed;
      try {
        parsed = JSON.parse(evt.data);
      } catch (_e) {
        return;
      }
      if (!parsed || typeof parsed !== "object") {
        return;
      }
      if (!parsed.type && fallbackType) {
        parsed.type = fallbackType;
      }
      onEvent(parsed);
    };

    for (const type of SSE_EVENT_TYPES) {
      es.addEventListener(type, (evt) => dispatch(type, evt));
    }

    es.addEventListener("message", (evt) => dispatch("message", evt));

    es.addEventListener("error", (evt) => {
      if (evt && typeof evt.data === "string" && evt.data) {
        dispatch("error", evt);
        return;
      }
      onEvent({
        type: "stream_error",
        readyState: es.readyState,
      });
    });

    return es;
  },

  reports() {
    return request("/api/reports");
  },

  report(mode, slug) {
    return request(`/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}`);
  },

  deleteReport(mode, slug) {
    return request(`/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}`, {
      method: "DELETE",
    });
  },

  imageUrl(mode, slug, filename) {
    return `/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}/images/${encodeSeg(filename)}`;
  },

  downloadUrl(mode, slug, fmt) {
    return `/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}/${encodeSeg(fmt)}`;
  },

  chatHistory(mode, slug) {
    return request(`/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}/chat`);
  },

  chatAsk(mode, slug, question) {
    return request(`/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}/chat`, {
      method: "POST",
      body: { question },
    });
  },

  chatClear(mode, slug) {
    return request(`/api/reports/${encodeSeg(mode)}/${encodeSeg(slug)}/chat`, {
      method: "DELETE",
    });
  },
};
