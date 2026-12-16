# AIMS MCP Server

AIMS includes a [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server so other AI assistants (Claude Code, Claude Desktop, Cursor, etc.) can generate reports, inspect saved reports, and query live biomedical data sources directly.

## Available Tools

- `generate_report` — Run the full AIMS biomedical report pipeline and save the report (takes 1–5 minutes).
- `list_reports` — List saved AIMS reports with topic, mode, slug, timestamp, and item counts.
- `get_report` — Retrieve a saved report as a compact `summary`, `markdown` (full or single section), or `json`.
- `get_report_sources` — List cited sources for a saved report (`id`, `title`, `year`, `journal`, `url`, `study_type`, `cited_by`).
- `ask_report` — Ask a question grounded strictly in a saved report using your configured AI provider.
- `search_literature` — Search PubMed or Europe PMC for biomedical articles.
- `search_clinical_trials` — Search ClinicalTrials.gov v2 studies or active late-stage pipeline trials.
- `get_drug_approvals` — Look up US FDA drug approvals (NDA/BLA) via Drugs@FDA.
- `get_drug_label_and_safety` — Fetch openFDA drug label sections and top FAERS adverse event reports.
- `get_research_funding` — Fetch active NIH-funded projects and 10-year funding totals via NIH RePORTER.
- `get_patient_resources` — Fetch plain-language patient education resources from NLM MedlinePlus.
- `get_gene_associations` — Look up top disease–gene target associations via Open Targets.
- `get_compound` — Fetch chemical properties and descriptions from PubChem.

## Configuration

Replace `/ABSOLUTE/PATH` with the absolute path to your `AIMedicalScientist` checkout.

### Claude Code

```bash
claude mcp add aims -- /ABSOLUTE/PATH/.venv/bin/aims mcp
```

### Claude Desktop / Cursor

```json
{
  "mcpServers": {
    "aims": {
      "command": "/ABSOLUTE/PATH/.venv/bin/aims",
      "args": ["mcp"]
    }
  }
}
```

### Streamable HTTP Mode

```bash
/ABSOLUTE/PATH/.venv/bin/aims mcp --http --port 8790
```

Endpoint: `http://127.0.0.1:8790/mcp`
