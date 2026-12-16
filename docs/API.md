# AIMS local web API contract (v3)

Single-user local app. All JSON. Paths under `/api`. `mode` is `medical|research`; `slug` matches
`aims.pipeline.is_valid_slug`; anything else is 404. Models named below are in `src/aims/models.py`.

## App
- `GET /api/health` → `{"version": "3.1.0", "desktop": bool}` (`desktop` true when env `AIMS_DESKTOP=1` or frozen app)
- `GET /api/sections?mode=` → `[{"key","title","description","categories": [str]|null}]`
- `GET /api/categories` → `[str]` treatment categories

## AI provider switching
- `GET /api/providers` → `{"active": {"id","label","model"}, "options": [{"id","label","kind": "api|subscription|offline","available": bool,"detail","default_model","active": bool}]}`
- `PUT /api/provider` body `{"id": str, "model": str|null}` → same shape as GET. 400 `{"detail": "..."}` if unknown/unavailable. Persists (data/settings.json) and applies to later runs and chat.

## Runs
- `POST /api/reports` body `{"topic": str(1-200), "mode", "sections": [key]|null, "categories": [str]|null, "use_llm": bool=true, "enrich": bool=true, "depth": "standard"|"deep"="standard"}` → `{"id": str}`; 422 bad input; 429 when 2 jobs already run.
- `GET /api/jobs/{id}` → `{"id","topic","mode","state": "running|done|error","slug": str|null,"error": str|null,"started_at"}` (404 unknown)
- `GET /api/reports/{id}/events` → Server-Sent Events. Replays all past events to late subscribers. Each SSE message: `event: <type>` and `data: <json>` where json is:
  `{"type","message","section_key","section_title","status","sources_count","completed","total","data": {...},"ts": iso8601}`
  Types:
  - `report_started` data `{"topic","mode","provider_label","sections":[{"key","title"}]}`
  - `stage` data `{"stage": "context|sections|enrichment|insights|finalizing","label": str}`
  - `context_fetched`
  - `section_started`, `sources_fetched` (sources_count set; data `{"titles": [up to 3 source titles]}`), `section_done` (status ok|evidence_only|refused; data `{"findings": int, "top_findings": [up to 2 finding titles]}`), `section_failed`
  - `discovery` — one interesting thing found; data `{"kind": "paper|trial|image|gene|drug|finding|number|summary","title": str,"detail": str,"url": str|null}`
  - `counter` data `{"sources": int,"findings": int,"trials": int,"images": int}` (running totals)
  - `report_done` data `{"mode","slug"}`
  - terminal: `done` data `{"mode","slug","topic"}` or `error` (message set)

## Saved reports
- `GET /api/reports` → `[{"topic","mode","slug","generated_at","provider","model","findings_count","sources_count","trials_count","has_insights": bool,"hero_image": filename|null}]` newest first
- `GET /api/reports/{mode}/{slug}` → full `Report` JSON (insights, images, charts, key_numbers, gene_associations, known_drugs, adverse_events, approvals, pipeline_trials, funded_projects, funding_by_year, patient_resources, sections, sources, trials, compound, stats)
- `DELETE /api/reports/{mode}/{slug}` → 204 (removes that report folder)
- `GET /api/reports/{mode}/{slug}/images/{filename}` → image bytes (filename must equal a `ReportImage.filename` of that report; else 404). Cache-Control: private, max-age=86400
- Downloads (Content-Disposition: attachment): `/api/reports/{mode}/{slug}/pdf`, `/md`, `/json`, `/html` (standalone HTML file)

## Chat about a report
- `GET /api/reports/{mode}/{slug}/chat` → `{"messages": [ChatMessage], "provider": {"id","label","model"} | null}`
- `POST /api/reports/{mode}/{slug}/chat` body `{"question": str(1-2000)}` → `{"user": ChatMessage, "assistant": ChatMessage}`; 409 `{"detail"}` when no AI provider is active; 502 `{"detail"}` on provider failure (can take up to a few minutes with subscription CLIs)
- `DELETE /api/reports/{mode}/{slug}/chat` → 204

`ChatMessage`: `{"role": "user|assistant","content": markdown,"source_ids":[str],"followups":[str],"provider": str|null,"created_at"}`

## Frontend module contract (src/aims/web/static)
ES modules, no build step, no CDN. `index.html` loads `/static/js/main.js` (type=module) and `/static/css/base.css` + `/static/css/report.css`.
- `js/api.js` exports `api` with: `health()`, `sections(mode)`, `categories()`, `providers()`, `setProvider(id, model)`, `createReport(body)`, `job(id)`, `events(id, onEvent) -> EventSource`, `reports()`, `report(mode, slug)`, `deleteReport(mode, slug)`, `imageUrl(mode, slug, filename)`, `downloadUrl(mode, slug, fmt)`, `chatHistory(mode, slug)`, `chatAsk(mode, slug, question)`, `chatClear(mode, slug)`. All return parsed JSON or throw `Error` with `.status` and the server `detail` as message.
- `js/main.js` hash router: `#/` home, `#/run/<jobId>` live status, `#/report/<mode>/<slug>` report (optional `?chat=1`).
- `js/report.js` exports `async function mountReport(container: HTMLElement, {mode, slug}): Promise<() => void>` (returns an unmount/cleanup function). It imports `./charts.js` and `./chat.js` itself.
- `js/util.js` (owned by main/shell agent) exports `el(tag, attrs, ...children)`, `fmtDate(iso)`, `fmtNumber(n)`, `escapeText(s)`, `renderMarkdown(mdString) -> DocumentFragment` (safe subset: paragraphs, bullets, bold, italic, inline code, links restricted to http/https, built with DOM APIs, never innerHTML).
- CSS custom properties (defined in base.css, used by report.css): `--bg, --bg-elev, --bg-elev-2, --border, --text, --text-dim, --text-faint, --accent, --accent-2, --accent-3, --radius, --radius-lg, --shadow, --font-sans, --font-serif, --font-mono`, evidence colors `--ev-established, --ev-emerging, --ev-speculative, --ev-insufficient`, chart series `--series-1..8`, `--surface-chart`.
