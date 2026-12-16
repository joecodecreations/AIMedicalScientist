"""Fast offline tests for the AIMS MCP server."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from aims import mcp_server
from aims.pipeline import slugify
from tests.conftest import make_settings
from tests.test_render import _sample_report

EXPECTED_TOOLS = {
    "generate_report",
    "list_reports",
    "get_report",
    "get_report_sources",
    "ask_report",
    "search_literature",
    "search_clinical_trials",
    "get_drug_approvals",
    "get_drug_label_and_safety",
    "get_research_funding",
    "get_patient_resources",
    "get_gene_associations",
    "get_compound",
}


def _save_sample_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    settings = make_settings(tmp_path)
    report = _sample_report()
    slug = slugify(report.topic)
    report_dir = settings.data_dir / report.mode.value / slug
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    monkeypatch.setattr(mcp_server, "_get_settings", lambda: settings)
    return report.mode.value, slug


def test_registers_expected_tools() -> None:
    tools = asyncio.run(mcp_server.mcp.list_tools())
    names = {tool.name for tool in tools}
    assert EXPECTED_TOOLS.issubset(names)


@pytest.mark.asyncio
async def test_list_get_and_sources_for_saved_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mode, slug = _save_sample_report(tmp_path, monkeypatch)

    reports = await mcp_server.list_reports()
    assert len(reports) == 1
    assert reports[0]["slug"] == slug
    assert reports[0]["mode"] == mode
    assert reports[0]["findings_count"] >= 1
    assert reports[0]["sources_count"] >= 1

    summary = await mcp_server.get_report(mode=mode, slug=slug, format="summary")
    assert isinstance(summary, dict)
    assert summary["slug"] == slug
    assert summary["overview"]
    assert isinstance(summary["sections"], list)
    assert summary["sections"][0]["key"] == "overview"
    assert summary["sections"][0]["findings_count"] == 2

    markdown = await mcp_server.get_report(mode=mode, slug=slug, format="markdown")
    assert isinstance(markdown, str)
    assert "Clinical Overview" in markdown

    section_md = await mcp_server.get_report(
        mode=mode, slug=slug, format="markdown", section="overview"
    )
    assert isinstance(section_md, str)
    assert "Clinical Overview" in section_md

    full_json = await mcp_server.get_report(mode=mode, slug=slug, format="json")
    assert isinstance(full_json, dict)
    assert full_json["topic"] == reports[0]["topic"]

    sources = await mcp_server.get_report_sources(mode=mode, slug=slug, limit=10)
    assert isinstance(sources, list)
    assert len(sources) >= 1
    assert sources[0]["id"] == "PMID:38000001"
    assert sources[0]["study_type"] == "Systematic Review"


@pytest.mark.asyncio
async def test_unknown_slug_returns_error_dict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = make_settings(tmp_path)
    monkeypatch.setattr(mcp_server, "_get_settings", lambda: settings)

    res = await mcp_server.get_report(mode="medical", slug="does-not-exist", format="summary")
    assert isinstance(res, dict)
    assert "error" in res

    src_res = await mcp_server.get_report_sources(mode="medical", slug="does-not-exist")
    assert isinstance(src_res, dict)
    assert "error" in src_res

    ask_res = await mcp_server.ask_report(
        mode="medical", slug="does-not-exist", question="What is the prognosis?"
    )
    assert isinstance(ask_res, dict)
    assert "error" in ask_res
