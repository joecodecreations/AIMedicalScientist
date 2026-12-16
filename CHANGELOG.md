# Changelog

All notable changes to **A.I. Medical Scientist (AIMS)** are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.2.0] - 2026-12-16

### Added
- **MCP server** (`aims mcp`, stdio or `--http`): 13 tools for generating reports, reading and questioning saved reports, and querying the underlying data sources. Documented in `docs/MCP.md`.
- **Library page** at `#/library`; the home page now shows the three most recent reports with a link to the full library.
- `effort` is passed to subscription CLIs that support it (Google AI / `agy`), default `medium`.

### Changed
- Default `concurrency` and `cli_concurrency` raised to 24 so all sections fetch and synthesize at once (previously 4 and 3).
- Executive insights and image placement run concurrently.
- Non-zero CLI exits are retried up to twice with a short backoff.

### Fixed
- Drugs@FDA lookups fall back to product fields when a record has no `openfda` block.

## [3.1.0] - 2026-12-15

### Added
- **New enrichment sources**: openFDA Drugs@FDA (US drug approvals), NIH RePORTER v2 (funded projects and annual funding totals), MedlinePlus (plain-language patient resources), ClinicalTrials.gov late-stage Phase 2/3 pipeline, and OpenAlex batched PubMed citation counts.
- **Study-type classification**: Automatic `study_type` assignment on every `Source` via `aims.study_types.classify_study_type` (with preprints mapped to `preprint`).
- **Expanded sections**: Added `diagnosis`, `guidelines_reviews`, `breakthroughs`, `emerging_therapies`, and `living_with` to medical mode, and `pharmacokinetics`, `guidelines_reviews`, and `breakthroughs` to research mode.
- **New charts, key numbers & insights**: Added `sources_by_study_type`, `pipeline_by_phase`, `nih_funding_by_year`, and `approvals_timeline` charts; added late-stage trials, FDA-approved drugs, and latest FY NIH funding key numbers (capped at 8); added `on_the_horizon` insights (including Phase 3 recruiting trial fallback in evidence-only mode) and enriched report chat context.
- **Deep research depth**: Added `depth: standard|deep` to `ReportOptions`, CLI (`--depth`), and `POST /api/reports`, doubling section `retmax` (capped at 20) and pipeline/funding limits.

### Changed
- Raised default `cli_concurrency` from 2 to 3.

## [3.0.0] - 2026-12-15

### Added
- **Live status page & parallel enrichment**: Real-time SSE progress streaming with parallel `sections` and `enrichment` stages, live source/finding/trial/image counters, and a discovery feed.
- **New biomedical data sources**: Europe PMC (citation-ranked landmark studies and preprints), Open Targets Platform (disease–gene associations, known drugs, and mechanisms), openFDA FAERS (spontaneous adverse event counts), and Wikipedia / Wikimedia Commons (topic summaries and licensed images with per-image attribution), plus PubChem 2D structure images.
- **Interactive reports, insights & charts**: Executive insights synthesis (`src/aims/insights.py`), renderer-agnostic charts (`src/aims/charts.py`) and key-number tiles, and LLM/heuristic inline image placement with optional English caption translation (`caption_en`).
- **Chat with a report**: Source-grounded follow-up Q&A with clickable citations (`src/aims/chat.py`).
- **In-app AI switcher**: Top-bar provider/model switcher persisted in `data/settings.json` (overrides `AIMS_PROVIDER` while keeping `.env` defaults).
- **Desktop apps**: Native desktop wrapper (`aims app`, `pip install -e ".[desktop]"`) with macOS (`packaging/build_macos.sh`) and Windows (`packaging/build_windows.ps1` / GitHub Actions workflow) build scripts.
- **New report options**: `enrich` and `images` flags in `aims.toml`, CLI (`--no-enrich`, `--no-images`), and Web UI.

## [2.1.0] - 2026-12-15

### Added
- **Subscription CLI LLM providers (`src/aims/llm/cli_provider.py`)**: Opt-in providers (`grok-cli`, `claude-cli`, `gemini-cli`, `chatgpt-cli`) that shell out directly via `asyncio.create_subprocess_exec` to locally signed-in `grok`, `claude`, `agy`, and `codex` CLIs in an isolated temporary directory, with schema-enforced JSON extraction, one automatic validation retry, `AIMS_CLI_TIMEOUT` (default 300s), and `AIMS_CLI_CONCURRENCY` (default 2).
- **`aims doctor` Subscription CLIs table**: Reports whether `grok`, `claude`, `agy`, and `codex` are installed on `PATH`, their resolved paths, and the corresponding `AIMS_PROVIDER` value without executing the binaries.
- **Web UI subscription provider support**: Displays the human-readable provider label and model in the header, enables the "Use AI synthesis" toggle for configured CLI providers, and mentions both API keys and `AIMS_PROVIDER=grok-cli|claude-cli|gemini-cli|chatgpt-cli` in the evidence-only hint.

## [2.0.0] - 2026-12-15

### Added
- **Evidence-grounded async pipeline (`src/aims/`)**: Full Python 3.11+ rewrite structured around Pydantic v2 models, declarative section registries for Medical and Research modes, concurrent section execution, strict citation verification (invalid source IDs dropped; uncited findings flagged `unverified`), and isolated per-section failure/refusal handling.
- **Four public biomedical data sources** with polite async rate limiting, retry/backoff on HTTP 429/5xx, and SHA-256 on-disk response caching:
  - **PubMed (NCBI E-utilities)** (`esearch` + `efetch` XML parser for labelled abstracts, authors, publication years, and publication types)
  - **ClinicalTrials.gov API v2** (condition and intervention queries with structured trial metadata)
  - **openFDA Drug Labeling API** (prescribing information sections including indications, dosage, boxed warnings, interactions, adverse reactions, and overdosage)
  - **PubChem PUG REST** (compound identifiers, molecular formula/weight, IUPAC name, SMILES, and descriptions)
- **Pluggable LLM providers & evidence-only mode**:
  - Official **Anthropic** (`AsyncAnthropic`) and **OpenAI / OpenAI-compatible** (`AsyncOpenAI`, with JSON-mode fallback for custom `base_url` endpoints) structured-output providers with automatic environment-based detection
  - Deterministic **Mock** provider for offline testing and demos
  - **Evidence-only mode** (`--no-llm` / `provider="none"`) that compiles retrieved biomedical records directly with zero LLM calls
- **CLI (`aims`)**: Built with Typer and Rich, providing `aims research`, `aims sections`, `aims render`, `aims doctor`, `aims serve`, `--version`, TOML configuration via `aims.toml`, and section/category/format filtering.
- **Local Web UI (`aims serve`)**: FastAPI application with Server-Sent Events (SSE) live progress streaming, strict slug and path-traversal validation, Content-Security-Policy and security headers, and JSON/HTML/PDF/Markdown report endpoints.
- **Multi-format report renderers**: Self-contained **Markdown**, auto-escaped standalone **HTML5**, multi-page **PDF** (ReportLab Platypus with cover page, table of contents, tables, and page numbers), and structured **JSON**.
- **Tests, CI, and packaging**: Offline `pytest` + `pytest-asyncio` suite using `httpx.MockTransport` fixtures, GitHub Actions CI matrix across Python 3.11/3.12/3.13 (`ruff check`, `ruff format --check`, `pytest`), `Dockerfile` (non-root `python:3.13-slim`), and `.dockerignore`.
