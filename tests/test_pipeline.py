"""Tests for pipeline orchestration, citation validation, slugs, provider factory, and options."""

from __future__ import annotations

from pathlib import Path

import pytest

from aims.config import ReportOptions, Settings
from aims.llm.factory import create_provider, detect_provider_info
from aims.llm.mock import MockLLMProvider
from aims.models import EvidenceLevel, FindingDraft, Mode
from aims.pipeline import (
    ProgressEvent,
    is_valid_slug,
    run_report,
    slugify,
    validate_citations,
)
from tests.conftest import REPO_ROOT, make_mock_transport, make_settings


def test_validate_citations_drops_invalid_and_marks_unverified() -> None:
    drafts = [
        FindingDraft(
            title="Valid + invalid citation",
            summary="Supported finding.",
            details=["Detail 1"],
            evidence_level=EvidenceLevel.established,
            source_ids=["PMID:38000001", "PMID:99999999", "PMID:38000001"],
        ),
        FindingDraft(
            title="Only invalid citations",
            summary="Hallucinated reference.",
            evidence_level=EvidenceLevel.speculative,
            source_ids=["PMID:00000000", "FDA:bogus"],
        ),
        FindingDraft(
            title="No citations at all",
            summary="Uncited claim.",
            evidence_level=EvidenceLevel.insufficient,
            source_ids=[],
        ),
    ]
    validated = validate_citations(drafts, {"PMID:38000001", "PMID:38000002"})

    assert len(validated) == 3
    assert validated[0].source_ids == ["PMID:38000001"]
    assert validated[0].unverified is False

    assert validated[1].source_ids == []
    assert validated[1].unverified is True

    assert validated[2].source_ids == []
    assert validated[2].unverified is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Lung Cancer", "lung-cancer"),
        ("  COVID-19 (SARS-CoV-2)  ", "covid-19-sars-cov-2"),
        ("", "report"),
        ("!!!///...", "report"),
    ],
)
def test_slugify_basic_cases(raw: str, expected: str) -> None:
    assert slugify(raw) == expected


def test_slugify_truncates_very_long_strings() -> None:
    long_topic = "super-long-biomedical-topic-" * 10
    slug = slugify(long_topic)
    assert len(slug) <= 120
    assert is_valid_slug(slug)


@pytest.mark.parametrize(
    ("candidate", "valid"),
    [
        ("lung-cancer", True),
        ("covid-19", True),
        ("a", True),
        ("a" * 120, True),
        ("../x", False),
        ("a/b", False),
        ("a\\b", False),
        ("..", False),
        ("", False),
        ("-leading-dash", False),
        ("UpperCase", False),
        ("a" * 121, False),
    ],
)
def test_is_valid_slug_rejects_traversal_and_invalid(candidate: str, valid: bool) -> None:
    assert is_valid_slug(candidate) is valid


def test_provider_factory_auto_selection_and_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "AIMS_PROVIDER",
        "AIMS_MODEL",
        "ANTHROPIC_API_KEY",
        "AIMS_ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "AIMS_ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "AIMS_OPENAI_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    # None configured -> evidence-only ("none")
    settings_none = Settings(_env_file=None)
    assert detect_provider_info(settings_none) == ("none", None, "Evidence-only")
    assert create_provider(settings_none) is None

    # OpenAI key only -> openai
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-openai")
    settings_oai = Settings(_env_file=None)
    prov_name, model_name, prov_label = detect_provider_info(settings_oai)
    assert prov_name == "openai"
    assert model_name is not None
    assert prov_label == "OpenAI"
    oai_provider = create_provider(settings_oai)
    assert oai_provider is not None
    assert oai_provider.name == "openai"

    # Anthropic key takes precedence over OpenAI in auto mode
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    settings_ant = Settings(_env_file=None)
    prov_name, model_name, prov_label = detect_provider_info(settings_ant)
    assert prov_name == "anthropic"
    assert model_name is not None
    assert prov_label == "Anthropic"
    ant_provider = create_provider(settings_ant)
    assert ant_provider is not None
    assert ant_provider.name == "anthropic"

    # Explicit mock and none overrides
    mock_provider = create_provider(settings_ant, override_provider="mock")
    assert isinstance(mock_provider, MockLLMProvider)
    assert create_provider(settings_ant, override_provider="none") is None

    with pytest.raises(ValueError, match="Unknown provider"):
        create_provider(settings_ant, override_provider="bogus")


async def test_full_pipeline_medical_mode_with_mock_llm(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    options = ReportOptions(mode=Mode.medical, max_sources=4)
    events: list[ProgressEvent] = []

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        MockLLMProvider(),
        settings=settings,
        on_event=events.append,
        http_transport=transport,
        save=True,
    )

    assert report.topic == "Lung Cancer"
    assert report.mode == Mode.medical
    assert report.provider == "mock"
    assert report.stats.sections_total == 18
    assert report.stats.sections_ok == 18
    assert report.stats.sections_error == 0
    assert report.stats.findings_count > 0
    assert report.stats.unverified_findings_count == 0
    assert len(report.trials) == 2
    assert len(report.sources) >= 4
    report_dir = tmp_path / "data" / "medical" / "lung-cancer"
    assert (report_dir / "report.json").is_file()

    # Enrichment, images on disk, charts, key_numbers, insights
    assert len(report.images) >= 1
    for img in report.images:
        assert img.filename is not None
        assert (report_dir / "images" / img.filename).is_file()
    assert len(report.charts) >= 1
    assert len(report.key_numbers) >= 1
    assert report.insights is not None
    assert report.insights.headline
    assert len(report.gene_associations) >= 1
    assert len(report.known_drugs) >= 1
    assert len(report.approvals) >= 1
    assert len(report.pipeline_trials) >= 1
    assert len(report.funded_projects) >= 1
    assert len(report.funding_by_year) >= 1
    assert len(report.patient_resources) >= 1
    assert all(src.study_type for src in report.sources.values())
    pubmed_sources = [s for s in report.sources.values() if s.kind == "pubmed"]
    assert any(s.cited_by is not None for s in pubmed_sources)

    # Preprints guardrail: never above speculative and notes not peer reviewed
    by_key = {s.key: s for s in report.sections}
    assert "landmark_studies" in by_key
    assert "preprints" in by_key
    assert "not peer reviewed" in by_key["preprints"].summary.lower()
    for finding in by_key["preprints"].findings:
        assert finding.evidence_level in {EvidenceLevel.speculative, EvidenceLevel.insufficient}

    # Event contract checks
    assert events[0].type == "report_started"
    assert "sections" in events[0].data
    assert "provider_label" in events[0].data
    assert events[0].ts
    assert events[-1].type == "report_done"
    assert events[-1].data == {"mode": "medical", "slug": "lung-cancer"}

    event_types = {e.type for e in events}
    assert {"stage", "discovery", "counter", "sources_fetched", "section_done"} <= event_types

    stages = [e.data["stage"] for e in events if e.type == "stage"]
    assert "context" in stages
    assert "sections" in stages
    assert "insights" in stages
    assert "finalizing" in stages

    discoveries = [e for e in events if e.type == "discovery"]
    assert len(discoveries) >= 3
    for d in discoveries:
        assert {"kind", "title", "detail", "url"} <= set(d.data.keys())

    counters = [e for e in events if e.type == "counter"]
    assert len(counters) >= 1
    for c in counters:
        assert {"sources", "findings", "trials", "images"} <= set(c.data.keys())

    src_fetched = [e for e in events if e.type == "sources_fetched"]
    assert any("titles" in e.data for e in src_fetched)
    sec_done = [e for e in events if e.type == "section_done"]
    assert all("findings" in e.data and "top_findings" in e.data for e in sec_done)


async def test_full_pipeline_research_mode_with_mock_llm(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    options = ReportOptions(mode=Mode.research, max_sources=4)

    report = await run_report(
        "Metformin",
        Mode.research,
        options,
        MockLLMProvider(),
        settings=settings,
        http_transport=transport,
        save=True,
    )

    assert report.topic == "Metformin"
    assert report.mode == Mode.research
    assert report.stats.sections_total == 16
    assert report.stats.sections_ok == 16
    assert report.compound is not None
    assert report.compound["cid"] == 4091
    assert any(src.kind == "openfda" for src in report.sources.values())
    assert any(src.kind == "pubchem" for src in report.sources.values())
    assert len(report.trials) == 2
    assert report.insights is not None
    assert len(report.adverse_events) >= 1
    assert len(report.known_drugs) >= 1
    assert len(report.charts) >= 1
    assert len(report.key_numbers) >= 1
    report_dir = tmp_path / "data" / "research" / "metformin"
    assert any(img.kind == "pubchem_structure" for img in report.images)
    for img in report.images:
        assert img.filename is not None
        assert (report_dir / "images" / img.filename).is_file()


async def test_full_pipeline_evidence_only_mode(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    options = ReportOptions(
        mode=Mode.medical,
        sections=["overview", "symptoms", "clinical_trials"],
        max_sources=4,
    )

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        provider=None,
        settings=settings,
        http_transport=transport,
        save=False,
    )

    assert report.provider == "none"
    assert report.model is None
    assert report.insights is not None
    assert any(item.kind == "on_the_horizon" for item in report.insights.items)
    by_key = {sec.key: sec for sec in report.sections}
    assert by_key["overview"].status == "evidence_only"
    assert by_key["symptoms"].status == "evidence_only"
    assert by_key["clinical_trials"].status == "ok"
    assert report.stats.sections_evidence_only == 2
    assert report.stats.sections_ok == 1


async def test_source_500_degrades_only_its_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _noop_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("aims.sources.base.asyncio.sleep", _noop_sleep)

    settings = make_settings(tmp_path)
    transport = make_mock_transport(status_overrides={"clinicaltrials.gov": 500})
    options = ReportOptions(
        mode=Mode.medical,
        sections=["overview", "symptoms", "clinical_trials"],
        max_sources=4,
    )

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        MockLLMProvider(),
        settings=settings,
        http_transport=transport,
        save=False,
    )

    by_key = {sec.key: sec for sec in report.sections}
    assert by_key["overview"].status == "ok"
    assert by_key["symptoms"].status == "ok"
    assert by_key["clinical_trials"].status == "error"
    assert by_key["clinical_trials"].error is not None
    assert "500" in by_key["clinical_trials"].error
    assert report.stats.sections_error == 1
    assert report.stats.sections_ok == 2


async def test_provider_refusal_marks_sections_refused(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    options = ReportOptions(
        mode=Mode.medical,
        sections=["overview", "clinical_trials"],
        max_sources=4,
    )

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        MockLLMProvider(refuse=True),
        settings=settings,
        http_transport=transport,
        save=False,
    )

    by_key = {sec.key: sec for sec in report.sections}
    assert by_key["overview"].status == "refused"
    assert by_key["overview"].findings == []
    assert by_key["overview"].source_ids  # raw sources retained
    assert by_key["clinical_trials"].status == "ok"
    assert report.stats.sections_refused == 1
    assert report.stats.sections_ok == 1


async def test_section_and_category_filtering_through_report_options(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    options = ReportOptions(
        mode=Mode.medical,
        sections=["overview", "curative_treatments", "symptoms"],
        skip_sections=["symptoms"],
        categories=["rx", "surgery"],
        max_sources=4,
    )

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        MockLLMProvider(),
        settings=settings,
        http_transport=transport,
        save=False,
    )

    keys = [sec.key for sec in report.sections]
    assert keys == ["overview", "curative_treatments"]

    curative = report.sections[1]
    finding_cats = {f.category for f in curative.findings if f.category is not None}
    assert finding_cats <= {"rx", "surgery"}
    assert len(finding_cats) > 0


def test_report_options_from_toml_shipped_aims_toml(tmp_path: Path) -> None:
    shipped = REPO_ROOT / "aims.toml"
    opts = ReportOptions.from_toml(shipped)

    assert opts.topic == "Lung Cancer"
    assert opts.mode == Mode.medical
    assert opts.max_sources == 8
    assert opts.use_cache is True
    assert opts.formats == ["pdf", "html", "md", "json"]
    assert opts.skip_sections == []
    assert "rx" in opts.categories
    assert "homeopathic" in opts.categories

    custom_toml = tmp_path / "custom.toml"
    custom_toml.write_text(
        """
[report]
topic = "Metformin"
mode = "research"
max_sources = 5
formats = ["md", "json"]
use_cache = false
enrich = false
images = false

[llm]
provider = "mock"
model = "mock-custom"

[sections]
overview = true
toxicity = false

[categories]
rx = true
homeopathic = false
""",
        encoding="utf-8",
    )
    custom = ReportOptions.from_toml(custom_toml)
    assert custom.topic == "Metformin"
    assert custom.mode == Mode.research
    assert custom.max_sources == 5
    assert custom.use_cache is False
    assert custom.enrich is False
    assert custom.images is False
    assert custom.provider == "mock"
    assert custom.model == "mock-custom"
    assert custom.skip_sections == ["toxicity"]
    assert "rx" in custom.categories
    assert "homeopathic" not in custom.categories


async def test_pipeline_enrich_false_skips_enrichment_keeps_computed_charts(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    options = ReportOptions(
        mode=Mode.medical,
        sections=["overview", "symptoms", "landmark_studies", "preprints"],
        max_sources=4,
        enrich=False,
    )

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        MockLLMProvider(),
        settings=settings,
        http_transport=transport,
        save=False,
    )

    assert report.images == []
    assert report.gene_associations == []
    assert report.known_drugs == []
    chart_ids = {c.id for c in report.charts}
    assert "publications_by_year" not in chart_ids
    assert "top_gene_associations" not in chart_ids
    assert "evidence_levels" in chart_ids
    assert [s.key for s in report.sections] == [
        "overview",
        "symptoms",
        "landmark_studies",
        "preprints",
    ]


async def test_pipeline_tolerates_failing_enrichment_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _noop_sleep(_: float) -> None:
        return None

    monkeypatch.setattr("aims.sources.base.asyncio.sleep", _noop_sleep)

    settings = make_settings(tmp_path)
    transport = make_mock_transport(status_overrides={"api.platform.opentargets.org": 500})
    options = ReportOptions(
        mode=Mode.medical,
        sections=["overview", "clinical_trials"],
        max_sources=4,
        enrich=True,
    )

    report = await run_report(
        "Lung Cancer",
        Mode.medical,
        options,
        MockLLMProvider(),
        settings=settings,
        http_transport=transport,
        save=True,
    )

    assert report.stats.sections_error == 0
    assert report.gene_associations == []
    assert report.known_drugs == []
    assert len(report.images) >= 1


def test_strip_inline_citations_removes_raw_source_ids() -> None:
    from aims.pipeline import strip_inline_citations

    text = "T2D is common (PMID:41842862) and rising (PMID:1, NCT01234567; FDA:abc-1:toxicity) ."
    assert strip_inline_citations(text) == "T2D is common and rising."
    assert (
        strip_inline_citations("HbA1c (7%) and eGFR (30 mL/min)")
        == "HbA1c (7%) and eGFR (30 mL/min)"
    )
