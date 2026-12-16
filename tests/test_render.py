"""Tests for Markdown, HTML, PDF renderers and write_outputs."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image as PILImage

from aims.models import (
    DISCLAIMER,
    AdverseEventCount,
    Chart,
    ChartSeries,
    DrugApproval,
    EvidenceLevel,
    Finding,
    FundedProject,
    GeneAssociation,
    Insight,
    Insights,
    KeyNumber,
    KnownDrug,
    Mode,
    PatientResource,
    PipelineTrial,
    Report,
    ReportImage,
    ReportStats,
    Section,
    Source,
    Trial,
)
from aims.render import render_html, render_markdown, render_pdf, write_outputs
from aims.render.svg_charts import chart_to_svg


def _sample_report(*, inject_xss: bool = False) -> Report:
    xss_payload = "<script>alert('xss')</script>"
    finding_summary = (
        f"Summary with injected payload {xss_payload}."
        if inject_xss
        else "Third-generation inhibitors improve progression-free survival."
    )
    finding_title = (
        f"EGFR Targeted Therapy {xss_payload}" if inject_xss else "EGFR Targeted Therapy"
    )

    sources = {
        "PMID:38000001": Source(
            id="PMID:38000001",
            kind="pubmed",
            title="Targeted Therapy Advances in NSCLC",
            url="https://pubmed.ncbi.nlm.nih.gov/38000001/",
            year=2024,
            journal="Journal of Clinical Oncology",
            authors=["Smith J", "Patel A"],
            snippet="Targeted therapies improved outcomes.",
            publication_types=["Systematic Review"],
        ),
        "PUBCHEM:4091": Source(
            id="PUBCHEM:4091",
            kind="pubchem",
            title="PubChem Compound Summary: Metformin (CID 4091)",
            url="https://pubchem.ncbi.nlm.nih.gov/compound/4091",
            journal="NCBI PubChem",
            snippet="C4H11N5",
        ),
    }

    sections = [
        Section(
            key="overview",
            title="Clinical Overview",
            description="High-level clinical overview.",
            summary="Concise overview of Lung Cancer.",
            findings=[
                Finding(
                    title=finding_title,
                    summary=finding_summary,
                    details=[
                        f"Detail line {xss_payload}" if inject_xss else "Phase III RCT evidence.",
                    ],
                    evidence_level=EvidenceLevel.established,
                    category="rx",
                    source_ids=["PMID:38000001"],
                    unverified=False,
                ),
                Finding(
                    title="Unverified Claim",
                    summary="Claim without retrieved citation.",
                    details=[],
                    evidence_level=EvidenceLevel.insufficient,
                    category="homeopathic",
                    source_ids=[],
                    unverified=True,
                ),
            ],
            source_ids=["PMID:38000001"],
            status="ok",
        ),
    ]

    trials = [
        Trial(
            nct_id="NCT05000001",
            title="Phase 3 Study of Targeted Therapy",
            status="RECRUITING",
            phases=["PHASE3"],
            conditions=["Lung Cancer"],
            interventions=["Osimertinib"],
            summary="Evaluates progression-free survival.",
            url="https://clinicaltrials.gov/study/NCT05000001",
        )
    ]

    return Report(
        topic="Lung Cancer",
        mode=Mode.medical,
        provider="mock",
        model="mock-deterministic-v2",
        overview="Evidence-grounded overview for Lung Cancer.",
        sections=sections,
        sources=sources,
        trials=trials,
        compound={
            "cid": 4091,
            "name": "Metformin",
            "formula": "C4H11N5",
            "weight": "129.16",
            "url": "https://pubchem.ncbi.nlm.nih.gov/compound/4091",
        },
        disclaimer=DISCLAIMER,
        stats=ReportStats(
            sections_total=1,
            sections_ok=1,
            sources_count=2,
            findings_count=2,
            unverified_findings_count=1,
            trials_count=1,
            elapsed_seconds=0.42,
        ),
    )


def test_render_markdown_contains_topic_citations_and_disclaimer() -> None:
    report = _sample_report()
    md = render_markdown(report)

    assert md.strip()
    assert "# Lung Cancer" in md
    assert "[1]" in md
    assert "PMID:38000001" in md
    assert "NCT05000001" in md
    assert "Not supported by a retrieved source" in md
    assert "not be used as a substitute for professional medical advice" in md


def test_render_html_contains_content_and_escapes_script_tags() -> None:
    report = _sample_report(inject_xss=True)
    html = render_html(report)

    assert html.strip()
    assert "Lung Cancer" in html
    assert "PMID:38000001" in html
    assert "not be used as a substitute for professional medical advice" in html
    assert "<script>alert('xss')</script>" not in html
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in html


def test_render_pdf_starts_with_pdf_magic(tmp_path: Path) -> None:
    report = _sample_report()
    pdf_path = tmp_path / "lung-cancer_medical.pdf"
    render_pdf(report, pdf_path)

    assert pdf_path.is_file()
    raw = pdf_path.read_bytes()
    assert raw.startswith(b"%PDF")
    assert len(raw) > 1000


def test_write_outputs_returns_all_four_paths(tmp_path: Path) -> None:
    report = _sample_report()
    written = write_outputs(report, tmp_path / "out")

    assert set(written.keys()) == {"pdf", "html", "md", "json"}
    for fmt, path in written.items():
        assert path.is_file(), f"Missing output for {fmt}"
        assert path.stat().st_size > 0

    assert written["pdf"].read_bytes().startswith(b"%PDF")
    parsed = Report.model_validate_json(written["json"].read_text(encoding="utf-8"))
    assert parsed.topic == "Lung Cancer"
    assert len(parsed.sections) == 1


def _create_tiny_png(path: Path, color: tuple[int, int, int] = (37, 125, 224)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = PILImage.new("RGB", (32, 24), color=color)
    img.save(path, format="PNG")


def _rich_report(
    report_dir: Path | None = None, *, inject_xss: bool = False
) -> tuple[Report, Path | None]:
    xss = "<script>alert('xss')</script>"
    base = _sample_report(inject_xss=inject_xss)

    base.sources["EUROPEPMC:PPR123"] = Source(
        id="EUROPEPMC:PPR123",
        kind="europepmc",
        title="Preprint Study on Targeted Inhibitors",
        url="https://europepmc.org/article/PPR/PPR123",
        year=2025,
        journal="medRxiv",
        authors=["Lee K", "Chen M"],
        is_preprint=True,
        open_access=True,
        cited_by=42,
    )

    if report_dir is not None:
        _create_tiny_png(report_dir / "images" / "hero.png", (37, 125, 224))
        _create_tiny_png(report_dir / "images" / "inline.png", (0, 184, 148))
        _create_tiny_png(report_dir / "images" / "gallery.png", (244, 114, 48))

    base.insights = Insights(
        headline="Third-generation EGFR inhibitors remain the standard of care.",
        items=[
            Insight(
                kind="takeaway",
                title=f"Durable PFS benefit {xss}" if inject_xss else "Durable PFS benefit",
                text="Phase III trials demonstrate consistent progression-free survival gains.",
                source_ids=["PMID:38000001"],
                unverified=False,
            ),
            Insight(
                kind="open_question",
                title="Optimal resistance sequencing",
                text="Best post-progression regimen remains under active investigation.",
                source_ids=[],
                unverified=True,
            ),
        ],
    )

    base.key_numbers = [
        KeyNumber(label="Registered trials", value="1,240", note="ClinicalTrials.gov"),
        KeyNumber(label="Median PFS", value="18.9 mo", note="Phase III"),
    ]

    cat_a = f"Phase 1 {xss}" if inject_xss else "Phase 1"
    base.charts = [
        Chart(
            id="trials_by_phase",
            kind="bar",
            title="Trials by Phase",
            categories=[cat_a, "Phase 2", "Phase 3"],
            series=[ChartSeries(name="Trials", values=[12, 28, 19])],
            source_note="Source: ClinicalTrials.gov",
            section_key=None,
        ),
        Chart(
            id="top_targets",
            kind="hbar",
            title="Top Gene Targets",
            categories=["EGFR", "ALK", "KRAS"],
            series=[ChartSeries(name="Score", values=[0.95, 0.88, 0.76])],
            source_note="Source: Open Targets",
            section_key=None,
        ),
        Chart(
            id="pubs_by_year",
            kind="line",
            title="Publications by Year",
            categories=["2022", "2023", "2024"],
            series=[
                ChartSeries(name="PubMed", values=[110, 145, 190]),
                ChartSeries(name="Preprints", values=[15, 22, 34]),
            ],
            source_note="Source: PubMed & Europe PMC",
            section_key="overview",
        ),
        Chart(
            id="study_status",
            kind="stacked_bar",
            title="Study Status by Phase",
            categories=["Phase 2", "Phase 3"],
            series=[
                ChartSeries(name="Recruiting", values=[14, 9]),
                ChartSeries(name="Completed", values=[11, 15]),
            ],
            source_note="Source: ClinicalTrials.gov",
            section_key="overview",
        ),
        Chart(
            id="evidence_levels",
            kind="donut",
            title="Evidence Levels",
            categories=["Established", "Emerging", "Speculative", "Insufficient"],
            series=[ChartSeries(name="Findings", values=[4, 3, 2, 1])],
            source_note="Source: AIMS synthesis",
            section_key=None,
        ),
    ]

    base.images = [
        ReportImage(
            id="hero-lung",
            kind="wikimedia",
            title="Lung Anatomy",
            caption="Diagram of human lungs.",
            credit="Wikimedia Contributor",
            license="CC BY-SA 4.0",
            source_url="https://commons.wikimedia.org/wiki/File:Lung.png",
            remote_url="https://upload.wikimedia.org/lung.png",
            filename="hero.png",
            mime="image/png",
            role="hero",
        ),
        ReportImage(
            id="inline-egfr",
            kind="pubchem_structure",
            title="EGFR Inhibitor Structure",
            caption="2D chemical structure.",
            credit="NCBI PubChem",
            license="Public domain",
            source_url="https://pubchem.ncbi.nlm.nih.gov/compound/4091",
            remote_url="https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/4091/PNG",
            filename="inline.png",
            mime="image/png",
            role="inline",
            section_key="overview",
        ),
        ReportImage(
            id="gallery-extra",
            kind="wikimedia",
            title="Histology Slide",
            caption="Adenocarcinoma histology.",
            credit="Pathology Atlas",
            license="CC BY 4.0",
            source_url="https://commons.wikimedia.org/wiki/File:Histo.png",
            remote_url="https://upload.wikimedia.org/histo.png",
            filename="gallery.png",
            mime="image/png",
            role="gallery",
        ),
    ]

    base.gene_associations = [
        GeneAssociation(
            symbol="EGFR",
            name="Epidermal growth factor receptor",
            score=0.95,
            url="https://platform.opentargets.org/target/ENSG00000146648",
        )
    ]
    base.known_drugs = [
        KnownDrug(
            name="Osimertinib",
            drug_type="Small molecule",
            mechanism="EGFR tyrosine kinase inhibitor",
            max_phase=4.0,
            url="https://platform.opentargets.org/drug/CHEMBL3353410",
        )
    ]
    base.adverse_events = [
        AdverseEventCount(term="Rash", count=1520),
        AdverseEventCount(term="Diarrhoea", count=980),
    ]
    return base, report_dir


def test_rich_report_html_markdown_pdf_and_xss(tmp_path: Path) -> None:
    report_dir = tmp_path / "report_data"
    report, rdir = _rich_report(report_dir, inject_xss=True)

    # HTML assertions
    html = render_html(report, report_dir=rdir)
    assert "Third-generation EGFR inhibitors remain the standard of care." in html
    assert "<svg" in html
    assert "data:image/png;base64," in html
    assert "CC BY-SA 4.0" in html
    assert "<script>alert('xss')</script>" not in html
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in html

    # Markdown assertions
    md = render_markdown(report, report_dir=rdir)
    assert "![" in md
    assert "Wikimedia Contributor" in md
    assert "| Category |" in md or "| ---" in md

    # PDF assertions (with and without report_dir)
    pdf_with_dir = tmp_path / "rich_with_dir.pdf"
    render_pdf(report, pdf_with_dir, report_dir=rdir)
    assert pdf_with_dir.read_bytes().startswith(b"%PDF")

    pdf_no_dir = tmp_path / "rich_no_dir.pdf"
    render_pdf(report, pdf_no_dir, report_dir=None)
    assert pdf_no_dir.read_bytes().startswith(b"%PDF")

    # write_outputs with report_dir
    written = write_outputs(report, tmp_path / "out_rich", report_dir=rdir)
    assert set(written.keys()) == {"pdf", "html", "md", "json"}
    assert written["pdf"].read_bytes().startswith(b"%PDF")


def test_chart_to_svg_parses_for_all_kinds_and_empty_data() -> None:
    report, _ = _rich_report(None)
    for chart in report.charts:
        svg = chart_to_svg(chart)
        root = ET.fromstring(svg)
        assert root.tag.endswith("svg")

    for kind in ("bar", "hbar", "line", "stacked_bar", "donut"):
        empty_chart = Chart(
            id=f"empty_{kind}",
            kind=kind,  # type: ignore[arg-type]
            title=f"Empty {kind}",
            categories=[],
            series=[],
        )
        svg = chart_to_svg(empty_chart)
        root = ET.fromstring(svg)
        assert root.tag.endswith("svg")


def _full_new_fields_report(*, inject_xss: bool = False) -> Report:
    xss = "<script>alert('xss')</script>"
    report, _ = _rich_report(None, inject_xss=inject_xss)

    report.sources["PMID:38000001"].study_type = "systematic_review"
    report.sources["PMID:38000001"].cited_by = 128
    report.sources["EUROPEPMC:PPR123"].study_type = "preprint"

    assert report.insights is not None
    report.insights.items.append(
        Insight(
            kind="on_the_horizon",
            title="Bispecific antibody combinations",
            text="Early Phase 3 readouts suggest improved durability in resistant disease.",
            source_ids=["PMID:38000001"],
            unverified=False,
        )
    )

    report.patient_resources = [
        PatientResource(
            title=f"Lung Cancer Overview {xss}" if inject_xss else "Lung Cancer Overview",
            summary="Plain-language guide to symptoms, diagnosis, and treatment options.",
            url="https://medlineplus.gov/lungcancer.html",
        )
    ]

    report.pipeline_trials = [
        PipelineTrial(
            nct_id="NCT06000002",
            title="Phase 2 Study of Novel Inhibitor",
            phase="Phase 2",
            status="RECRUITING",
            interventions=["Drug B"],
            sponsor="BioTech Corp",
            completion_date="2027-06",
            has_results=False,
            url="https://clinicaltrials.gov/study/NCT06000002",
        ),
        PipelineTrial(
            nct_id="NCT06000001",
            title=f"Phase 3 Pivotal Trial {xss}" if inject_xss else "Phase 3 Pivotal Trial",
            phase="Phase 3",
            status="ACTIVE_NOT_RECRUITING",
            interventions=["Drug A", "Chemotherapy"],
            sponsor="Global Pharma",
            completion_date="2026-12",
            has_results=True,
            url="https://clinicaltrials.gov/study/NCT06000001",
        ),
    ]

    report.approvals = [
        DrugApproval(
            application_number="NDA208065",
            brand_name="Tagrisso",
            generic_name="osimertinib",
            sponsor="AstraZeneca",
            approval_date="2015-11-13",
            latest_action_date="2024-09-25",
            latest_action="Supplement: Efficacy",
            url="https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo=208065",
        ),
        DrugApproval(
            application_number="BLA761210",
            brand_name="Rybrevant",
            generic_name="amivantamab",
            sponsor="Janssen",
            approval_date="2021-05-21",
            latest_action_date="2024-08-19",
            latest_action="New indication approval",
            url="https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo=761210",
        ),
    ]

    report.funded_projects = [
        FundedProject(
            project_num="R01CA123456",
            title="Targeting EGFR Resistance Mechanisms",
            organization="Dana-Farber Cancer Institute",
            fiscal_year=2025,
            award_amount=1_200_000,
            institute="NCI",
            url="https://reporter.nih.gov/project-details/R01CA123456",
        ),
        FundedProject(
            project_num="U01CA654321",
            title="Liquid Biopsy Biomarkers in NSCLC",
            organization="Memorial Sloan Kettering",
            fiscal_year=2024,
            award_amount=860_000,
            institute="NCI",
            url="https://reporter.nih.gov/project-details/U01CA654321",
        ),
    ]
    report.funding_by_year = {2024: 860_000, 2025: 1_200_000}
    return report


def test_exporters_render_all_new_sections_and_pdf_caps(tmp_path: Path) -> None:
    report = _full_new_fields_report(inject_xss=True)

    # Markdown
    md = render_markdown(report)
    assert "## In Plain Language" in md
    assert "MedlinePlus, U.S. National Library of Medicine" in md
    assert "Plain-language guide to symptoms, diagnosis, and treatment options." in md
    assert "## Treatment Pipeline" in md
    assert (
        "Listing a trial is not an endorsement; ask a clinician before considering enrolment." in md
    )
    assert md.index("### Phase 3") < md.index("### Phase 2")
    assert "NCT06000001" in md
    assert "## FDA Approvals" in md
    assert (
        "U.S. FDA records only; approval for one use does not mean approval for this condition."
        in md
    )
    assert md.index("Rybrevant (amivantamab)") < md.index("Tagrisso (osimertinib)")
    assert "## Funded Research" in md
    assert "$2.1M" in md
    assert "$1.2M" in md
    assert "Dana-Farber Cancer Institute" in md
    assert "### On the horizon" in md
    assert "Bispecific antibody combinations" in md
    assert "Systematic review" in md
    assert "cited by 128" in md

    # HTML
    html = render_html(report)
    assert "In Plain Language" in html
    assert "MedlinePlus, U.S. National Library of Medicine" in html
    assert "Treatment Pipeline" in html
    assert (
        "Listing a trial is not an endorsement; ask a clinician before considering enrolment."
        in html
    )
    assert html.index("Phase 3") < html.index("Phase 2")
    assert "FDA Approvals" in html
    assert (
        "U.S. FDA records only; approval for one use does not mean approval for this condition."
        in html
    )
    assert html.index("Rybrevant (amivantamab)") < html.index("Tagrisso (osimertinib)")
    assert "Funded Research" in html
    assert "$2.1M" in html
    assert "$1.2M" in html
    assert "On the horizon" in html
    assert "Systematic review" in html
    assert "cited by 128" in html
    assert "<script>alert('xss')</script>" not in html
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in html

    # PDF (including >30 pipeline trials and >15 funded projects to exercise row caps)
    for i in range(32):
        report.pipeline_trials.append(
            PipelineTrial(
                nct_id=f"NCT07{i:06d}",
                title=f"Extra Pipeline Trial {i}",
                phase="Phase 3",
                status="RECRUITING",
                interventions=["Drug X"],
                sponsor="Sponsor X",
                completion_date="2028-01",
                has_results=False,
                url=f"https://clinicaltrials.gov/study/NCT07{i:06d}",
            )
        )
    for i in range(18):
        report.funded_projects.append(
            FundedProject(
                project_num=f"R01CA9{i:05d}",
                title=f"Extra Funded Project {i}",
                organization="Research University",
                fiscal_year=2025,
                award_amount=500_000,
                institute="NCI",
                url=f"https://reporter.nih.gov/project-details/R01CA9{i:05d}",
            )
        )

    pdf_path = tmp_path / "full_new_fields.pdf"
    render_pdf(report, pdf_path)
    raw = pdf_path.read_bytes()
    assert raw.startswith(b"%PDF")
    assert len(raw) > 2000
