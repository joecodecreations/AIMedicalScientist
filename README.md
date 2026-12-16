# A.I. Medical Scientist

## An evidence-grounded research and healthcare report generator

![A.I. Medical Scientist](images/aims-banner.jpg)

## See it in action

The macOS desktop app generating a live *Migraine* report and walking through the result
(same interface in the web app and the Windows build):

[![AIMS macOS app demo](docs/media/aims-mac-demo.gif)](docs/media/aims-mac-demo.mp4)

▶ **[Watch the full 2-minute demo video](docs/media/aims-mac-demo.mp4)** (the waiting parts are sped up).

| | |
|---|---|
| **Ask a question** — type a disease, drug or gene<br>![Home](docs/media/01-home.jpg) | **Live status** — every source being read, as it happens<br>![Live status](docs/media/02-live-status.jpg) |
| **Live discoveries** — papers, trials and findings stream in<br>![Live discoveries](docs/media/03-live-discoveries.jpg) | **The report** — topic image, summary, downloads<br>![Report](docs/media/04-report.jpg) |
| **Key insights** — takeaways, breakthroughs, controversies, what is on the horizon<br>![Insights](docs/media/05-insights.jpg) | **Interactive charts** — hover for values, open the data table<br>![Charts](docs/media/06-charts.jpg) |
| **Images inside sections** — licensed and credited<br>![Images](docs/media/07-images-in-sections.jpg) | **Breakthroughs & late-stage results**<br>![Breakthroughs](docs/media/08-breakthroughs.jpg) |
| **Treatment pipeline** — Phase 2 and 3 trials by status<br>![Pipeline](docs/media/09-treatment-pipeline.jpg) | **FDA approvals** timeline<br>![FDA approvals](docs/media/10-fda-approvals.jpg) |
| **Funded research** — NIH projects and funding<br>![Funding](docs/media/11-funded-research.jpg) | **Chat with the report** — answers cite the report's sources<br>![Chat](docs/media/12-chat.jpg) |
| **Switch AI** — Grok, Claude, Google, ChatGPT subscriptions or API keys<br>![AI switcher](docs/media/13-ai-switcher.jpg) | **Light theme**<br>![Light theme](docs/media/14-light-theme.jpg) |

Images shown inside reports come from Wikipedia / Wikimedia Commons and PubChem and keep their own
licences; the credit is displayed with each image.

Give AIMS a disease, a drug, a gene or a compound. It pulls the published literature, registered
clinical trials, FDA labeling and chemistry data for that topic, has a language model write each
report section **only from those sources, with a citation on every finding**, and hands you a PDF,
HTML, Markdown and JSON report.

## Thesis

The extensive body of medical research generated in academic settings frequently goes unnoticed by
overburdened clinicians who could benefit from it. Language models plus plain engineering automation
can carry that research to the people who need it. A model's memory is not a source, though, so
version 2 retrieves the evidence first and makes the model cite it.

## What's new in 3.2

- **Much faster reports.** Every section now runs at the same time (up to 24 AI calls at once,
  was 3), the Google AI subscription runs at `medium` reasoning effort instead of its slow default,
  and the final insights and image-placement steps run together. Measured on the same machine:
  Grok about 165 s → 76 s; Google AI (agy) about 15 min → 2 min 40 s. Tune with
  `AIMS_CLI_CONCURRENCY`, `AIMS_CONCURRENCY` and `AIMS_EFFORT` (`low`, `medium`, `high`, `xhigh`).
- **MCP server.** `aims mcp` lets other AI tools (Claude Code, Claude Desktop, Cursor, …) generate
  reports, read and question saved reports, and query PubMed, ClinicalTrials.gov, FDA, NIH,
  MedlinePlus, Open Targets and PubChem directly. See [docs/MCP.md](docs/MCP.md).
- **Library is its own page.** "New report" shows the form and your three latest reports;
  "Library" lists everything.
- Transient AI-tool failures are retried automatically, and FDA approval lookups now find drugs
  whose records lack openFDA annotations (for example semaglutide).

## What's new in 3.1

- **New data sources**: US FDA drug approvals (**Drugs@FDA**), US federal research grants and annual funding trends (**NIH RePORTER**), plain-language patient guides (**MedlinePlus**), late-stage Phase 2/3 clinical pipeline tracking (**ClinicalTrials.gov**), and PubMed citation counts (**OpenAlex**).
- **Study-type classification**: Every source is classified into normalized study designs (Guideline, Meta-analysis, Systematic review, Randomized trial, Clinical trial, Observational study, Review, Case report, Preprint, Other).
- **New report sections**: Medical mode adds *Diagnosis, Screening & Biomarkers*, *Guidelines & Systematic Reviews*, *Breakthroughs & Late-Stage Results*, *Emerging & Experimental Therapies*, and *Living With It: Self-Management & Quality of Life*. Research mode adds *Pharmacokinetics & Special Populations*, *Guidelines & Systematic Reviews*, and *New Indications & Late-Stage Results*.
- **New charts, key numbers & horizon insights**: Charts for study-type mix, late-stage pipeline by phase/status, NIH funding by year, and FDA approval timeline; key numbers for late-stage trials, FDA-approved drugs, and latest FY NIH funding; and `on_the_horizon` insights (including evidence-only fallback from recruiting Phase 3 trials).
- **Deep research mode**: Pass `--depth deep` (CLI) or `"depth": "deep"` (web API) to double per-section source limits (up to 20) and pipeline/funding limits.

## What's new in v3.0.0

- **Live status page**: Real-time SSE progress view with parallel stage tracking, live counters, and a discovery feed of papers, trials, genes, and images as they arrive.
- **Interactive reports**: Executive insights synthesis, interactive charts (publication trends, trial phases/statuses, evidence strength, treatment categories, Open Targets gene associations, FAERS adverse events), and licensed Wikimedia Commons / PubChem visuals placed inline with sections.
- **Chat with a report**: Ask follow-up questions grounded strictly in the report's retrieved sources with clickable citations.
- **Top-bar AI switcher**: Switch between API providers, subscription CLIs, and evidence-only mode right in the UI without editing `.env`.
- **Desktop apps**: Native macOS and Windows desktop wrapper (`aims app`) alongside the local web server.

## How it works

```
topic + mode
    │
    ▼
┌─────────────────────────── per section, run concurrently ───────────────────────────┐
│ 1. Retrieve   PubMed · ClinicalTrials.gov · openFDA drug labels · PubChem           │
│ 2. Synthesize the model sees only the numbered sources and must cite them           │
│ 3. Validate   citations that don't match a retrieved source are dropped; a finding  │
│               left with none is flagged "not supported by a retrieved source"       │
└─────────────────────────────────────────────────────────────────────────────────────┘
    │
    ▼
report.json  →  PDF · HTML · Markdown
```

With no AI key configured, AIMS still runs in **evidence-only mode**: every section lists the
sources it retrieved (title, journal, year, abstract excerpt) with no synthesis.

## Install

Requires Python 3.11 or newer.

```bash
git clone git@github.com:joecodecreations/AIMedicalScientist.git
cd AIMedicalScientist
python3 -m venv .venv
.venv/bin/pip install -e .
cp .env.sample .env        # then add a key, or leave it empty for evidence-only mode
```

With [uv](https://docs.astral.sh/uv/): `uv venv && uv pip install -e .`

## Quick start

```bash
.venv/bin/aims doctor                                   # which AI provider is detected, are the data sources reachable
.venv/bin/aims research "Lung Cancer"                   # medical report -> reports/
.venv/bin/aims research "Metformin" --mode research     # single drug / molecule / gene
.venv/bin/aims research "Migraine" --no-llm             # evidence-only, no AI key needed
.venv/bin/aims serve --open                             # web UI at http://127.0.0.1:8787
```

A sample report (Migraine, written with a Grok subscription) is in [reports/sample.pdf](reports/sample.pdf).

## Two modes

In the app the two modes are labelled **Disease** (`--mode medical`) and **Drug or gene** (`--mode research`).

| Mode | Use it for | Sections |
|---|---|---|
| **Medical** | An illness, medical condition or cancer | Overview, symptoms, diagnosis, typical causes, non-typical causes, known genetic markers, speculative genetic markers, symptomatic treatments, curative treatments, preventative measures, guidelines & systematic reviews, recent research, breakthroughs, emerging therapies, living with it, landmark studies, preprints, clinical trials |
| **Research** | One item: a prescription drug, molecule, DNA biomarker or sequence, compound or chemical | Overview and identity, mechanism of action, established uses, speculative uses, dosage and administration, pharmacokinetics & special populations, toxicity (LD50 where sources state it), overdose and poison-control information, interactions, adverse effects, guidelines & systematic reviews, recent research, breakthroughs, landmark studies, preprints, clinical trials |

The three treatment sections in medical mode cover these categories, each of which can be switched
off: `rx`, `vitamins`, `surgery`, `genetics`, `nutritional`, `alternative`, `homeopathic`.

Run `aims sections --mode medical` or `--mode research` for the exact section keys.

## Evidence levels

Every finding carries one, graded from the cited sources:

| Level | Meaning |
|---|---|
| **Established** | Guidelines, FDA labeling, systematic reviews, meta-analyses or replicated randomized trials |
| **Emerging** | Early clinical studies, observational cohorts, narrative reviews |
| **Speculative** | Preclinical, in-vitro, animal or hypothesis-generating work |
| **Insufficient** | Weak, conflicting or uncontrolled evidence. Alternative and homeopathic claims without controlled trials land here, and the report says so |

## Command line

```
aims research "<topic>" [--mode medical|research] [--provider auto|anthropic|openai|grok-cli|claude-cli|gemini-cli|chatgpt-cli|mock|none]
                        [--model M] [--format pdf,html,md,json] [--out reports/]
                        [--sections a,b] [--skip a,b] [--categories rx,vitamins,...]
                        [--max-sources N] [--depth standard|deep] [--no-llm] [--no-cache] [--no-enrich] [--no-images]
                        [--config aims.toml]
aims sections [--mode ...]      list the sections for a mode
aims doctor                     show detected provider and ping each data source
aims render report.json         re-render a saved report into any format
aims serve [--host --port --open]   start the local web UI
aims app                        launch the native desktop app window
```

Each run also saves `data/<mode>/<topic>/report.json`, which `aims render` and the web UI read.

## Web UI

`aims serve` starts a local single-user app on `127.0.0.1:8787`: pick a topic, mode, sections,
categories, and enrichment/image toggles, watch each section and enrichment step live on the status
page, explore the finished interactive report (insights, charts, images, findings, and references),
and download it as PDF, Markdown or JSON. Earlier reports are listed in the sidebar. It has no
login, so keep it bound to your own machine.

Docker: `docker build -t aims . && docker run -p 8787:8787 --env-file .env aims`

## Chat with a report

Open any completed report in the web UI or desktop app and use the **Chat** panel to ask follow-up
questions. Answers are grounded strictly in the report's retrieved sources and return clickable
source citations.

## Switching AI

Use the **AI switcher** in the top bar of the web UI or desktop app to switch providers or models at
any time (API keys, subscription CLIs, or evidence-only mode). Your selection is saved to
`data/settings.json` and takes precedence over environment variables; `.env` / `AIMS_PROVIDER` still
works as the default when no in-app override is set.

## Desktop apps

- **Run from source**: `pip install -e ".[desktop]" && aims app`
- **macOS**: run `bash packaging/build_macos.sh` to build `dist/AIMS.app`. The bundle is unsigned,
  so right-click → **Open** the first time you launch it.
- **Windows**: build on Windows with `packaging\build_windows.ps1`, or run the GitHub Actions
  **desktop** workflow to produce the Windows artifact.

## Configuration

**AI provider** (`.env` or environment):

| Variable | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Use Claude (default model `claude-opus-5-5`) |
| `OPENAI_API_KEY` | Use OpenAI (default model `gpt-5`) |
| `AIMS_PROVIDER` | `auto` (default), `anthropic`, `openai`, `grok-cli`, `claude-cli`, `gemini-cli`, `chatgpt-cli`, `mock`, `none`. `auto` picks Anthropic if its key is set, then OpenAI, otherwise evidence-only (CLI subscriptions are opt-in) |
| `AIMS_MODEL` | Override the model (applies to both API and CLI providers) |
| `AIMS_EFFORT` | Reasoning effort for Claude (API) and the Google AI subscription: `low`, `medium` (default), `high`, `xhigh` |
| `AIMS_OPENAI_BASE_URL` | Any OpenAI-compatible endpoint (xAI Grok, Ollama, OpenRouter, LM Studio) |
| `AIMS_CLI_TIMEOUT` | Timeout in seconds for each subscription CLI call (default 300) |
| `AIMS_CLI_CONCURRENCY` | Maximum concurrent subscription CLI subprocesses (default 24) |
| `AIMS_NCBI_API_KEY`, `AIMS_NCBI_EMAIL` | Optional; raises the PubMed limit from 3 to 10 requests a second |
| `AIMS_CONCURRENCY` | Sections processed at once (default 4) |

### Use a subscription instead of an API key

If you already pay for an AI subscription and have its CLI installed and signed in on your machine, you can use it instead of an API key by setting `AIMS_PROVIDER` (or passing `--provider`). Run `aims doctor` to see which CLIs are detected on your `PATH`.

| `AIMS_PROVIDER` | CLI binary | Subscription | Requirement |
|---|---|---|---|
| `grok-cli` | `grok` | Grok / SuperGrok | `grok` CLI installed and signed in |
| `claude-cli` | `claude` | Claude Pro/Max | Claude Code (`claude`) installed and signed in |
| `gemini-cli` | `agy` | Google AI (Antigravity) | Antigravity (`agy`) CLI installed and signed in |
| `chatgpt-cli` | `codex` | ChatGPT Plus/Pro | OpenAI Codex (`codex`) CLI installed and signed in |

Each report section is synthesized in its own isolated CLI call (throttled by `AIMS_CLI_CONCURRENCY`, default 24), so a full 18-section report typically takes one to three minutes. Subscription CLIs are never chosen automatically in `auto` mode.

**Report defaults** live in [`aims.toml`](aims.toml): default topic and mode, sources per section,
`enrich` (enrichment data: trends, Open Targets, FAERS, trials summary), `images` (Wikimedia
Commons and PubChem visuals), output formats, and an on/off switch for every section and treatment
category. Command-line flags override the file.

## Data sources

All data sources are free and need no API key. Responses are cached on disk for 7 days under `data/cache`.

| Source | Used for | Terms |
|---|---|---|
| [PubMed E-utilities](https://www.ncbi.nlm.nih.gov/books/NBK25497/) | Abstracts for every section and publication trends by year | NCBI usage policy; abstracts may be under publisher copyright |
| [ClinicalTrials.gov API v2](https://clinicaltrials.gov/data-api/api) | Registered trials, phase and recruitment status summaries | Public domain with attribution |
| [openFDA drug labels, Drugs@FDA & FAERS](https://open.fda.gov/apis/drug/) | Indications, dosing, warnings, interactions, overdose, US FDA drug approvals (Drugs@FDA), and spontaneous adverse event reports (FAERS) | openFDA terms of service |
| [NIH RePORTER API v2](https://api.reporter.nih.gov/) | US NIH-funded biomedical research projects and annual federal funding totals | Public domain (NIH / US Government) |
| [MedlinePlus (NLM)](https://medlineplus.gov/about/developers/webservices/) | Plain-language patient health topic guides | Public domain (US National Library of Medicine) |
| [OpenAlex API](https://docs.openalex.org/) | Citation counts for PubMed articles | CC0 public domain |
| [PubChem PUG REST](https://pubchem.ncbi.nlm.nih.gov/docs/pug-rest) | Formula, weight, IUPAC name, SMILES, description, and 2D structure images | NCBI usage policy |
| [Europe PMC REST API](https://europepmc.org/RestfulWebService) | Citation-ranked landmark studies and recent preprints | Europe PMC terms of use |
| [Open Targets Platform](https://platform.opentargets.org/) | Disease–gene association scores, known drugs, and mechanisms | Open Targets data licence (CC0 / public data sources) |
| [Wikipedia & Wikimedia Commons](https://commons.wikimedia.org/) | Topic summaries and licensed medical/scientific images | Text under CC BY-SA; images keep their individual CC / public-domain licences and attribution is shown with each image |

## Limits

- A report is only as good as the abstracts the search returns. It reads abstracts, not full papers.
- The model is told to use only the supplied sources and each citation is checked against them, but
  the check confirms the source exists, not that the sentence reflects it. Read the source before
  relying on a finding.
- Rare topics, misspellings and brand names can return little or nothing. Try the generic name.
- Refused or failed sections are marked in the report instead of being filled in.
- **FAERS counts are spontaneous reports, not incidence**, and do not establish that a drug caused an event.
- **Open Targets scores rank evidence strength, not clinical risk.**
- **Preprints are not peer reviewed** and are graded as speculative at most.
- **FDA Drugs@FDA records are US-only**, and FDA approval of a drug does not imply approval for this specific condition.
- **NIH RePORTER covers US federal NIH funding only** and does not include industry, philanthropic, or non-US funding.
- **Clinical trial listings are not endorsements** of safety or efficacy.
- **MedlinePlus is general patient education**, not individualized medical advice.
- **Image relevance depends on the Wikipedia article** matched for the topic.

## Development

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/pytest -q
```

The tests run without network access or an AI key. Code lives in `src/aims`: `sources/` (API
clients), `llm/` (providers), `sections.py` (what each section searches for and asks),
`pipeline.py` (orchestration), `render/` (PDF, HTML, Markdown), `cli.py`, `web/`.

## Disclaimer & Disclosure

This system / code is intended to serve as a supplementary resource for medical professionals,
researchers, and individuals interested in obtaining a broad overview of diseases and related
treatments. It should not be used as a substitute for professional medical advice, diagnosis, or
treatment. The data and analysis provided by this automated platform are sourced from Large Language
Models and curated databases, and while we strive for accuracy, we cannot guarantee the completeness
or timeliness of the information presented.

Users are advised to consult qualified healthcare providers for personalized medical advice and
treatment. We disclaim any liability for any damages or adverse effects arising from the use or
reliance on the information provided by this system. Furthermore, the system does not endorse any
specific medication, treatment, or therapy, and the inclusion of such information does not imply its
effectiveness or suitability for any particular condition or individual.

By using this system, you acknowledge and agree to these limitations and assume all responsibility
and risk associated with the use of the information provided.
