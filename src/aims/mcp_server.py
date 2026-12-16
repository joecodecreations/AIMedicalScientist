"""Model Context Protocol (MCP) server for A.I. Medical Scientist (AIMS)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from pathlib import Path
from typing import Any, Literal

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # mcp >= 2.0 renamed FastMCP -> MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP  # type: ignore[assignment]

from aims.chat import answer_question
from aims.config import ReportOptions, Settings
from aims.models import Mode, Report, Source
from aims.pipeline import is_valid_slug, run_report, slugify
from aims.provider_settings import create_active_provider, effective_settings
from aims.render import render_markdown
from aims.sources.base import DiskCache, HTTPClient
from aims.sources.clinicaltrials import ClinicalTrialsClient
from aims.sources.drugsfda import DrugsFDAClient
from aims.sources.europepmc import EuropePMCClient
from aims.sources.faers import FAERSClient
from aims.sources.medlineplus import MedlinePlusClient
from aims.sources.nih_reporter import NIHReporterClient
from aims.sources.openfda import OpenFDAClient
from aims.sources.opentargets import OpenTargetsClient
from aims.sources.pubchem import PubChemClient
from aims.sources.pubmed import PubMedClient

# Route all logging to stderr so stdio MCP protocol frames on stdout are never corrupted.
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
logger = logging.getLogger(__name__)

MAX_LIMIT = 50
MAX_ABSTRACT_CHARS = 1500

mcp = FastMCP("aims")


def _get_settings() -> Settings:
    return Settings()


def _clamp_limit(limit: int, default: int = 10, maximum: int = MAX_LIMIT) -> int:
    if limit < 1:
        return default
    return min(limit, maximum)


def _truncate(text: str | None, max_chars: int = MAX_ABSTRACT_CHARS) -> str:
    if not text:
        return ""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rstrip() + "…"


def _report_dir(settings: Settings, mode: Mode, slug: str) -> Path:
    return settings.data_dir / mode.value / slug


def _load_saved_report(
    settings: Settings,
    mode_str: str,
    slug: str,
) -> tuple[Report | None, Path | None, dict[str, str] | None]:
    try:
        mode = Mode(mode_str.strip().lower())
    except ValueError:
        return (
            None,
            None,
            {"error": f"Invalid mode '{mode_str}'. Expected 'medical' or 'research'."},
        )

    clean_slug = slug.strip()
    if not is_valid_slug(clean_slug):
        return None, None, {"error": f"Invalid report slug '{slug}'."}

    rdir = _report_dir(settings, mode, clean_slug)
    report_file = rdir / "report.json"
    if not report_file.is_file():
        return None, None, {"error": f"Report not found: {mode.value}/{clean_slug}"}

    try:
        report = Report.model_validate_json(report_file.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, None, {"error": f"Failed to load report {mode.value}/{clean_slug}: {exc}"}

    return report, rdir, None


def _dump(obj: Any) -> dict[str, Any]:
    """Turn a pydantic model, a dataclass, or an object with ``to_dict`` into a plain dict."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if hasattr(obj, "to_dict"):
        return dict(obj.to_dict())
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return dict(vars(obj))


def _http_client(settings: Settings) -> HTTPClient:
    return HTTPClient(
        cache=DiskCache(settings.cache_dir, settings.cache_ttl_days),
        use_cache=True,
        timeout=25.0,
    )


def _serialize_source_brief(src: Source) -> dict[str, Any]:
    return {
        "id": src.id,
        "kind": src.kind,
        "title": src.title,
        "year": src.year,
        "journal": src.journal,
        "authors": src.authors[:5],
        "url": src.url,
        "study_type": src.study_type
        or (src.publication_types[0] if src.publication_types else None),
        "cited_by": src.cited_by,
        "abstract": _truncate(src.snippet),
    }


@mcp.tool()
async def generate_report(
    topic: str,
    mode: Literal["medical", "research"] = "medical",
    depth: Literal["standard", "deep"] = "standard",
) -> dict[str, Any]:
    """Generate a full evidence-grounded biomedical report and save it to disk.

    NOTE: Full report generation queries multiple live biomedical APIs and synthesizes
    every section with the configured AI provider; it typically takes 1–5 minutes.

    Args:
        topic: Disease, condition, drug, molecule, or biomarker to research.
        mode: Report mode — "medical" (clinical/patient-facing) or "research" (scientific/mechanistic).
        depth: Research depth — "standard" or "deep" (broader literature and pipeline retrieval).
    """
    clean_topic = topic.strip()
    if not clean_topic:
        return {"error": "Topic must not be empty."}

    try:
        mode_enum = Mode(mode)
        base_settings = _get_settings()
        eff_settings = effective_settings(base_settings)
        provider = create_active_provider(base_settings)
        options = ReportOptions(
            topic=clean_topic,
            mode=mode_enum,
            max_sources=eff_settings.max_sources,
            depth=depth,
        )
        report = await run_report(
            clean_topic,
            mode_enum,
            options,
            provider,
            settings=eff_settings,
            save=True,
        )
    except Exception as exc:
        logger.warning("generate_report failed: %s", exc)
        return {"error": str(exc)}

    slug = slugify(report.topic)
    insights_payload: dict[str, Any] | None = None
    if report.insights is not None:
        insights_payload = {
            "headline": report.insights.headline,
            "items": [
                {
                    "kind": item.kind,
                    "title": item.title,
                    "text": item.text,
                    "source_ids": item.source_ids,
                }
                for item in report.insights.items
            ],
        }

    return {
        "slug": slug,
        "mode": report.mode.value,
        "topic": report.topic,
        "provider": report.provider,
        "sections_ok": report.stats.sections_ok,
        "findings_count": report.stats.findings_count,
        "sources_count": report.stats.sources_count,
        "elapsed_seconds": report.stats.elapsed_seconds,
        "overview": report.overview,
        "insights": insights_payload,
        "report_resource": f"aims://reports/{report.mode.value}/{slug}",
    }


@mcp.tool()
async def list_reports() -> list[dict[str, Any]]:
    """List all saved AIMS reports with topic, mode, slug, timestamp, and item counts."""
    settings = _get_settings()
    data_dir = settings.data_dir
    items: list[dict[str, Any]] = []
    if not data_dir.is_dir():
        return items

    for mode in (Mode.medical, Mode.research):
        mode_dir = data_dir / mode.value
        if not mode_dir.is_dir():
            continue
        for slug_dir in mode_dir.iterdir():
            if not slug_dir.is_dir() or not is_valid_slug(slug_dir.name):
                continue
            report_file = slug_dir / "report.json"
            if not report_file.is_file():
                continue
            try:
                raw = json.loads(report_file.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    continue
            except (OSError, ValueError):
                continue

            stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
            raw_sections = raw.get("sections") if isinstance(raw.get("sections"), list) else []
            findings_count = (
                stats["findings_count"]
                if isinstance(stats.get("findings_count"), int)
                else sum(
                    len(sec.get("findings", []))
                    for sec in raw_sections
                    if isinstance(sec, dict) and isinstance(sec.get("findings"), list)
                )
            )
            sources_count = (
                stats["sources_count"]
                if isinstance(stats.get("sources_count"), int)
                else (len(raw["sources"]) if isinstance(raw.get("sources"), dict) else 0)
            )
            trials_count = (
                stats["trials_count"]
                if isinstance(stats.get("trials_count"), int)
                else (len(raw["trials"]) if isinstance(raw.get("trials"), list) else 0)
            )
            items.append(
                {
                    "topic": str(raw.get("topic") or slug_dir.name),
                    "mode": mode.value,
                    "slug": slug_dir.name,
                    "generated_at": str(raw.get("generated_at") or ""),
                    "provider": raw.get("provider"),
                    "findings_count": findings_count,
                    "sources_count": sources_count,
                    "trials_count": trials_count,
                }
            )

    items.sort(key=lambda item: item["generated_at"], reverse=True)
    return items


@mcp.tool()
async def get_report(
    mode: Literal["medical", "research"],
    slug: str,
    format: Literal["summary", "markdown", "json"] = "summary",
    section: str | None = None,
) -> dict[str, Any] | str:
    """Retrieve a saved AIMS report as a compact summary, Markdown, or full JSON.

    Args:
        mode: Report mode ("medical" or "research").
        slug: Report slug returned by list_reports or generate_report.
        format: Output format — "summary" (default), "markdown", or "json".
        section: Optional section key (used with format="markdown" to return only that section).
    """
    settings = _get_settings()
    report, rdir, err = _load_saved_report(settings, mode, slug)
    if err is not None or report is None:
        return err or {"error": "Report not found."}

    if format == "json":
        return report.model_dump(mode="json")

    if format == "markdown":
        if section:
            sec_key = section.strip().lower()
            matched = [s for s in report.sections if s.key == sec_key]
            if not matched:
                available = [s.key for s in report.sections]
                return {
                    "error": f"Section '{section}' not found. Available sections: {', '.join(available)}"
                }
            subset = report.model_copy(update={"sections": matched})
            return render_markdown(subset, report_dir=rdir)
        return render_markdown(report, report_dir=rdir)

    # Default: summary
    insights_payload: dict[str, Any] | None = None
    if report.insights is not None:
        insights_payload = {
            "headline": report.insights.headline,
            "items": [
                {
                    "kind": item.kind,
                    "title": item.title,
                    "text": item.text,
                    "source_ids": item.source_ids,
                }
                for item in report.insights.items
            ],
        }

    return {
        "topic": report.topic,
        "mode": report.mode.value,
        "slug": slug,
        "generated_at": report.generated_at.isoformat(),
        "provider": report.provider,
        "overview": report.overview,
        "insights": insights_payload,
        "sections": [
            {
                "key": sec.key,
                "title": sec.title,
                "status": sec.status,
                "findings_count": len(sec.findings),
                "summary": sec.summary,
            }
            for sec in report.sections
        ],
        "sources_count": len(report.sources),
        "trials_count": len(report.trials),
    }


@mcp.tool()
async def get_report_sources(
    mode: Literal["medical", "research"],
    slug: str,
    limit: int = 50,
) -> list[dict[str, Any]] | dict[str, str]:
    """Return the cited sources for a saved AIMS report.

    Args:
        mode: Report mode ("medical" or "research").
        slug: Report slug.
        limit: Maximum number of sources to return (default 50, max 50).
    """
    settings = _get_settings()
    report, _, err = _load_saved_report(settings, mode, slug)
    if err is not None or report is None:
        return err or {"error": "Report not found."}

    cap = _clamp_limit(limit, default=50, maximum=MAX_LIMIT)
    ordered_ids = report.ordered_source_ids()[:cap]
    result: list[dict[str, Any]] = []
    for sid in ordered_ids:
        src = report.sources.get(sid)
        if src is None:
            continue
        result.append(
            {
                "id": src.id,
                "title": src.title,
                "year": src.year,
                "journal": src.journal,
                "url": src.url,
                "study_type": src.study_type
                or (src.publication_types[0] if src.publication_types else None),
                "cited_by": src.cited_by,
            }
        )
    return result


@mcp.tool()
async def ask_report(
    mode: Literal["medical", "research"],
    slug: str,
    question: str,
) -> dict[str, Any]:
    """Ask a question grounded strictly in a saved AIMS report using the configured AI provider.

    Args:
        mode: Report mode ("medical" or "research").
        slug: Report slug.
        question: Question to answer from the report's findings and sources.
    """
    settings = _get_settings()
    report, _, err = _load_saved_report(settings, mode, slug)
    if err is not None or report is None:
        return err or {"error": "Report not found."}

    try:
        provider = create_active_provider(settings)
        if provider is None:
            return {"error": "No AI provider is configured (provider is 'none')."}
        msg = await answer_question(report, provider, question, history=[])
        return {
            "answer": msg.content,
            "source_ids": msg.source_ids,
        }
    except Exception as exc:
        logger.warning("ask_report failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def search_literature(
    query: str,
    limit: int = 10,
    source: Literal["pubmed", "europepmc"] = "pubmed",
) -> list[dict[str, Any]] | dict[str, str]:
    """Search biomedical literature on PubMed or Europe PMC.

    Args:
        query: Search query (disease, drug, mechanism, or PubMed query syntax).
        limit: Maximum results to return (default 10, max 50).
        source: Literature database — "pubmed" (default) or "europepmc".
    """
    clean_query = query.strip()
    if not clean_query:
        return {"error": "Query must not be empty."}
    cap = _clamp_limit(limit, default=10)
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            if source == "europepmc":
                sources = await EuropePMCClient(http).search(clean_query, limit=cap)
            else:
                client = PubMedClient(
                    http,
                    api_key=settings.ncbi_api_key,
                    email=settings.ncbi_email,
                )
                sources = await client.search(clean_query, retmax=cap)
        return [_serialize_source_brief(s) for s in sources[:cap]]
    except Exception as exc:
        logger.warning("search_literature failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def search_clinical_trials(
    query: str,
    limit: int = 10,
    late_stage_only: bool = False,
) -> list[dict[str, Any]] | dict[str, str]:
    """Search ClinicalTrials.gov v2 for clinical studies or late-stage pipeline trials.

    Args:
        query: Disease, condition, or intervention to search.
        limit: Maximum trials to return (default 10, max 50).
        late_stage_only: If True, return only active Phase 2/3 and Phase 3 pipeline trials.
    """
    clean_query = query.strip()
    if not clean_query:
        return {"error": "Query must not be empty."}
    cap = _clamp_limit(limit, default=10)
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            client = ClinicalTrialsClient(http)
            if late_stage_only:
                trials = await client.pipeline(clean_query, limit=cap)
                return [t.model_dump(mode="json") for t in trials[:cap]]
            studies = await client.search(clean_query, mode=Mode.medical, page_size=cap)
            return [s.model_dump(mode="json") for s in studies[:cap]]
    except Exception as exc:
        logger.warning("search_clinical_trials failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def get_drug_approvals(
    name: str,
    limit: int = 20,
) -> list[dict[str, Any]] | dict[str, str]:
    """Look up US FDA drug approvals (NDA/BLA) from Drugs@FDA.

    Args:
        name: Generic or brand drug name.
        limit: Maximum approval records to return (default 20, max 50).
    """
    clean_name = name.strip()
    if not clean_name:
        return {"error": "Drug name must not be empty."}
    cap = _clamp_limit(limit, default=20)
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            approvals = await DrugsFDAClient(http).approvals_for(
                [clean_name],
                limit_per_name=cap,
                max_names=1,
            )
        return [a.model_dump(mode="json") for a in approvals[:cap]]
    except Exception as exc:
        logger.warning("get_drug_approvals failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def get_drug_label_and_safety(name: str) -> dict[str, Any]:
    """Fetch openFDA structured drug label sections and top FAERS adverse event reports.

    Args:
        name: Generic or brand drug name.
    """
    clean_name = name.strip()
    if not clean_name:
        return {"error": "Drug name must not be empty."}
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            label = await OpenFDAClient(http).fetch_label(clean_name)
            faers = FAERSClient(http)
            total = await faers.total_reports(clean_name)
            reactions = await faers.top_reactions(clean_name, limit=15)

        label_data: dict[str, Any] | None = None
        if label is not None:
            raw_label = _dump(label)
            for key in ("indications", "warnings", "boxed_warning", "adverse_reactions", "dosage"):
                if isinstance(raw_label.get(key), str):
                    raw_label[key] = _truncate(raw_label[key])
            label_data = raw_label

        return {
            "name": clean_name,
            "label": label_data,
            "faers_total_reports": total,
            "faers_top_reactions": [r.model_dump(mode="json") for r in reactions],
        }
    except Exception as exc:
        logger.warning("get_drug_label_and_safety failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def get_research_funding(
    topic: str,
    limit: int = 10,
) -> dict[str, Any]:
    """Fetch active NIH-funded research projects and 10-year funding totals from NIH RePORTER.

    Args:
        topic: Disease, drug, or research topic.
        limit: Maximum projects to return (default 10, max 50).
    """
    clean_topic = topic.strip()
    if not clean_topic:
        return {"error": "Topic must not be empty."}
    cap = _clamp_limit(limit, default=10)
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            client = NIHReporterClient(http)
            projects = await client.search(clean_topic, limit=cap)
            by_year = await client.funding_by_year(clean_topic)

        project_dicts: list[dict[str, Any]] = []
        for proj in projects[:cap]:
            d = proj.model_dump(mode="json")
            if isinstance(d.get("abstract"), str):
                d["abstract"] = _truncate(d["abstract"])
            project_dicts.append(d)

        return {
            "topic": clean_topic,
            "projects": project_dicts,
            "funding_by_year": {str(k): v for k, v in sorted(by_year.items())},
        }
    except Exception as exc:
        logger.warning("get_research_funding failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def get_patient_resources(
    topic: str,
    limit: int = 5,
) -> list[dict[str, Any]] | dict[str, str]:
    """Fetch plain-language patient education resources from NLM MedlinePlus.

    Args:
        topic: Health condition, symptom, or treatment topic.
        limit: Maximum resources to return (default 5, max 50).
    """
    clean_topic = topic.strip()
    if not clean_topic:
        return {"error": "Topic must not be empty."}
    cap = _clamp_limit(limit, default=5)
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            resources = await MedlinePlusClient(http).search(clean_topic, limit=cap)
        result: list[dict[str, Any]] = []
        for res in resources[:cap]:
            d = res.model_dump(mode="json")
            if isinstance(d.get("summary"), str):
                d["summary"] = _truncate(d["summary"])
            result.append(d)
        return result
    except Exception as exc:
        logger.warning("get_patient_resources failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def get_gene_associations(
    disease: str,
    limit: int = 15,
) -> dict[str, Any]:
    """Look up top gene/target associations for a disease via Open Targets Platform.

    Args:
        disease: Disease or condition name.
        limit: Maximum associated genes to return (default 15, max 50).
    """
    clean_disease = disease.strip()
    if not clean_disease:
        return {"error": "Disease name must not be empty."}
    cap = _clamp_limit(limit, default=15)
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            client = OpenTargetsClient(http)
            match = await client.search_entity(clean_disease, "disease")
            if match is None:
                return {"error": f"No Open Targets disease found for '{clean_disease}'."}
            efo_id, matched_name = match
            targets = await client.disease_targets(efo_id, limit=cap)
        return {
            "disease": matched_name,
            "efo_id": efo_id,
            "associations": [t.model_dump(mode="json") for t in targets[:cap]],
        }
    except Exception as exc:
        logger.warning("get_gene_associations failed: %s", exc)
        return {"error": str(exc)}


@mcp.tool()
async def get_compound(name: str) -> dict[str, Any]:
    """Fetch chemical properties and description for a drug or molecule from PubChem.

    Args:
        name: Compound, drug, or molecule name.
    """
    clean_name = name.strip()
    if not clean_name:
        return {"error": "Compound name must not be empty."}
    settings = _get_settings()

    try:
        async with _http_client(settings) as http:
            compound = await PubChemClient(http).fetch_compound(clean_name)
        if compound is None:
            return {"error": f"No PubChem compound found for '{clean_name}'."}
        data = _dump(compound)
        if isinstance(data.get("description"), str):
            data["description"] = _truncate(data["description"])
        return data
    except Exception as exc:
        logger.warning("get_compound failed: %s", exc)
        return {"error": str(exc)}


def run_server(*, http: bool = False, port: int = 8790) -> None:
    """Start the AIMS MCP server over stdio (default) or Streamable HTTP."""
    if http:
        if hasattr(mcp.settings, "host"):
            mcp.settings.host = "127.0.0.1"
            mcp.settings.port = port
            mcp.run(transport="streamable-http")
        else:
            mcp.run(transport="streamable-http", host="127.0.0.1", port=port)
    else:
        mcp.run()


def main() -> None:
    """CLI entrypoint for `python -m aims.mcp_server`."""
    parser = argparse.ArgumentParser(description="Run the AIMS MCP server.")
    parser.add_argument(
        "--http",
        action="store_true",
        help="Serve over Streamable HTTP instead of stdio.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8790,
        help="Bind port for HTTP mode (default: 8790).",
    )
    args = parser.parse_args()
    run_server(http=args.http, port=args.port)


if __name__ == "__main__":
    main()
