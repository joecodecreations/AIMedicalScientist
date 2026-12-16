"""Tests for pure chart and key-number builders in aims.charts."""

from __future__ import annotations

from datetime import UTC, datetime

from aims.charts import build_charts, build_key_numbers
from aims.models import (
    AdverseEventCount,
    EvidenceLevel,
    Finding,
    GeneAssociation,
    Mode,
    Report,
    Section,
    Source,
)
from aims.sources.clinicaltrials import TrialsSummary


def _make_rich_report() -> Report:
    return Report(
        topic="Non-small cell lung cancer",
        mode=Mode.medical,
        generated_at=datetime(2026, 6, 1, tzinfo=UTC),
        sections=[
            Section(
                key="overview",
                title="Clinical Overview",
                description="Overview",
                findings=[
                    Finding(
                        title="F1",
                        summary="S1",
                        evidence_level=EvidenceLevel.established,
                        source_ids=["PMID:1"],
                    ),
                    Finding(
                        title="F2",
                        summary="S2",
                        evidence_level=EvidenceLevel.emerging,
                        source_ids=["PMID:2"],
                    ),
                ],
            ),
            Section(
                key="curative_treatments",
                title="Curative & Disease-Modifying Treatments",
                description="Treatments",
                findings=[
                    Finding(
                        title="EGFR TKI",
                        summary="Targeted therapy",
                        evidence_level=EvidenceLevel.established,
                        category="rx",
                        source_ids=["PMID:1"],
                    ),
                    Finding(
                        title="Lobectomy",
                        summary="Surgical resection",
                        evidence_level=EvidenceLevel.established,
                        category="surgery",
                        source_ids=["PMID:2"],
                    ),
                    Finding(
                        title="Herbal extract",
                        summary="Insufficient evidence",
                        evidence_level=EvidenceLevel.insufficient,
                        category="alternative",
                        source_ids=["PMID:3"],
                    ),
                ],
            ),
            Section(
                key="recent_research",
                title="Recent Research (Last 3 Years)",
                description="Recent",
                findings=[],
            ),
        ],
        sources={
            "PMID:1": Source(
                id="PMID:1", kind="pubmed", title="T1", url="https://example.com/1", year=2025
            ),
            "PMID:2": Source(
                id="PMID:2", kind="pubmed", title="T2", url="https://example.com/2", year=2024
            ),
            "PMID:3": Source(
                id="PMID:3", kind="pubmed", title="T3", url="https://example.com/3", year=2005
            ),
            "PMID:4": Source(
                id="PMID:4", kind="pubmed", title="T4", url="https://example.com/4", year=None
            ),
        },
        gene_associations=[
            GeneAssociation(
                symbol="EGFR",
                name="epidermal growth factor receptor",
                score=0.894,
                ensembl_id="ENSG00000146648",
                url="https://platform.opentargets.org/target/ENSG00000146648",
            ),
            GeneAssociation(
                symbol="ALK",
                name="ALK receptor tyrosine kinase",
                score=0.841,
                ensembl_id="ENSG00000171094",
                url="https://platform.opentargets.org/target/ENSG00000171094",
            ),
        ],
        adverse_events=[
            AdverseEventCount(term="NAUSEA", count=1200),
            AdverseEventCount(term="FATIGUE", count=950),
        ],
    )


def test_build_charts_complete_report() -> None:
    report = _make_rich_report()
    trials_summary = TrialsSummary(
        total=450,
        fetched=300,
        by_phase={"Phase 3": 80, "Phase 1": 50, "Phase 2": 120, "N/A": 50},
        by_status={"RECRUITING": 110, "COMPLETED": 140, "ACTIVE_NOT_RECRUITING": 50},
        by_start_year={2023: 100, 2024: 200},
    )
    charts = build_charts(
        report,
        publications_by_year={2022: 1200, 2023: 1350, 2024: 1500},
        trials_summary=trials_summary,
    )
    by_id = {c.id: c for c in charts}

    assert set(by_id) == {
        "publications_by_year",
        "trials_by_phase",
        "trials_by_status",
        "evidence_levels",
        "findings_by_category",
        "sources_by_year",
        "top_gene_associations",
        "adverse_event_reports",
    }

    pub_chart = by_id["publications_by_year"]
    assert pub_chart.kind == "line"
    assert pub_chart.section_key == "recent_research"
    assert pub_chart.categories == ["2022", "2023", "2024"]
    assert "current year is incomplete" in pub_chart.source_note

    phase_chart = by_id["trials_by_phase"]
    assert phase_chart.kind == "bar"
    assert phase_chart.categories == ["Phase 1", "Phase 2", "Phase 3", "N/A"]
    assert "300 of 450" in phase_chart.source_note

    status_chart = by_id["trials_by_status"]
    assert status_chart.kind == "hbar"
    assert status_chart.categories == ["Completed", "Recruiting", "Active, not recruiting"]

    ev_chart = by_id["evidence_levels"]
    assert ev_chart.kind == "stacked_bar"
    assert [s.name for s in ev_chart.series] == [
        "established",
        "emerging",
        "speculative",
        "insufficient",
    ]
    assert ev_chart.categories == ["Clinical Overview", "Curative & Disease-Modifying Treatments"]

    src_year_chart = by_id["sources_by_year"]
    assert src_year_chart.categories == ["≤2011", "2024", "2025"]
    assert src_year_chart.series[0].values == [1.0, 1.0, 1.0]

    gene_chart = by_id["top_gene_associations"]
    assert gene_chart.section_key == "known_genetic_markers"
    assert gene_chart.series[0].values == [0.89, 0.84]
    assert gene_chart.links == [
        "https://platform.opentargets.org/target/ENSG00000146648",
        "https://platform.opentargets.org/target/ENSG00000171094",
    ]

    ae_chart = by_id["adverse_event_reports"]
    assert ae_chart.section_key == "adverse_effects"
    assert "not incidence" in ae_chart.source_note


def test_build_charts_skips_empty_and_single_category_charts() -> None:
    empty_report = Report(topic="Rare Condition", mode=Mode.medical)
    charts = build_charts(
        empty_report,
        publications_by_year={2024: 10},  # only 1 non-zero year -> skipped
        trials_summary=TrialsSummary(
            total=1, fetched=1, by_phase={"Phase 1": 1}, by_status={"RECRUITING": 1}
        ),
    )
    assert charts == []


def test_findings_by_category_filters_sections_and_buckets_other() -> None:
    report = Report(
        topic="Migraine",
        mode=Mode.medical,
        sections=[
            Section(
                key="overview",
                title="Clinical Overview",
                description="",
                findings=[
                    Finding(title="Non-treatment", summary="S", category="rx"),
                    Finding(title="Non-treatment 2", summary="S", category="surgery"),
                ],
            ),
            Section(
                key="symptomatic_treatments",
                title="Symptomatic Treatments",
                description="",
                findings=[
                    Finding(title="Triptan", summary="S", category="rx"),
                    Finding(title="Custom device", summary="S", category="neuromodulation"),
                ],
            ),
            Section(
                key="preventative_measures",
                title="Preventative Measures",
                description="",
                findings=[
                    Finding(title="Magnesium", summary="S", category="vitamins"),
                ],
            ),
        ],
    )
    charts = build_charts(report)
    by_id = {c.id: c for c in charts}
    cat_chart = by_id["findings_by_category"]
    assert cat_chart.title == "Findings by Treatment Category"
    assert cat_chart.categories == ["Prescription (Rx)", "Vitamins & Supplements", "Other"]
    assert cat_chart.series[0].values == [1.0, 1.0, 1.0]


def test_build_key_numbers() -> None:
    report = _make_rich_report()
    tiles = build_key_numbers(
        report,
        publications_total=5420,
        trials_summary=TrialsSummary(total=450, fetched=300),
        faers_total=185420,
    )
    by_label = {t.label: t for t in tiles}
    assert by_label["Sources reviewed"].value == "4"
    assert by_label["Findings"].value == "5"
    assert by_label["Registered trials"].value == "450"
    assert by_label["PubMed papers (last 5 yrs)"].value == "5,420"
    assert by_label["Top association"].value == "EGFR"
    assert by_label["FAERS reports"].value == "185,420"


def test_v31_charts_and_key_numbers_cap() -> None:
    from aims.models import DrugApproval, PipelineTrial

    report = _make_rich_report()
    report.sources["PMID:1"].study_type = "guideline"
    report.sources["PMID:2"].study_type = "rct"
    report.sources["PMID:3"].study_type = "meta_analysis"
    report.sources["PMID:4"].study_type = "review"
    report.pipeline_trials = [
        PipelineTrial(
            nct_id="NCT01",
            title="Phase 3 Recruiting",
            phase="Phase 3",
            status="RECRUITING",
            url="https://clinicaltrials.gov/study/NCT01",
        ),
        PipelineTrial(
            nct_id="NCT02",
            title="Phase 2 Active",
            phase="Phase 2",
            status="ACTIVE_NOT_RECRUITING",
            url="https://clinicaltrials.gov/study/NCT02",
        ),
        PipelineTrial(
            nct_id="NCT03",
            title="Phase 2/3 Done",
            phase="Phase 2/3",
            status="COMPLETED",
            has_results=True,
            url="https://clinicaltrials.gov/study/NCT03",
        ),
    ]
    report.funding_by_year = {2023: 70_000_000, 2024: 84_200_000}
    report.approvals = [
        DrugApproval(
            application_number="NDA208065",
            brand_name="TAGRISSO",
            generic_name="OSIMERTINIB",
            approval_date="2015-11-13",
        ),
        DrugApproval(
            application_number="BLA125514",
            brand_name="KEYTRUDA",
            generic_name="PEMBROLIZUMAB",
            approval_date="2014-09-04",
        ),
    ]

    charts = build_charts(report)
    by_id = {c.id: c for c in charts}
    assert "sources_by_study_type" in by_id
    assert by_id["sources_by_study_type"].kind == "hbar"
    assert by_id["sources_by_study_type"].section_key is None

    assert "pipeline_by_phase" in by_id
    pipe = by_id["pipeline_by_phase"]
    assert pipe.kind == "stacked_bar"
    assert pipe.categories == ["Phase 2", "Phase 2/3", "Phase 3"]
    assert pipe.section_key == "clinical_trials"

    assert "nih_funding_by_year" in by_id
    nih = by_id["nih_funding_by_year"]
    assert nih.kind == "bar"
    assert nih.y_label == "US$ millions"
    assert nih.series[0].values == [70.0, 84.2]

    assert "approvals_timeline" in by_id
    app_chart = by_id["approvals_timeline"]
    assert app_chart.kind == "bar"
    assert app_chart.section_key == "breakthroughs"

    tiles = build_key_numbers(
        report,
        publications_total=5420,
        trials_summary=TrialsSummary(total=450, fetched=300),
        faers_total=185420,
    )
    assert len(tiles) <= 8
    by_label = {t.label: t for t in tiles}
    assert by_label["Late-stage trials"].value == "3"
    assert "1 recruiting" in by_label["Late-stage trials"].note
    assert by_label["FDA-approved drugs"].value == "2"
    assert by_label["NIH funding (latest FY)"].value == "$84.2M"
