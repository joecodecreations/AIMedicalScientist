"""Standalone HTML renderer for A.I. Medical Scientist reports."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape

from aims.models import Chart, Report, ReportImage, Source
from aims.render._common import (
    FAERS_CAVEAT,
    FDA_APPROVALS_CAVEAT,
    MEDLINEPLUS_CREDIT,
    PIPELINE_CAVEAT,
    build_citation_index,
    citation_numbers,
    compound_rows,
    evidence_label,
    format_authors_short,
    format_currency_compact,
    format_generated_date,
    format_max_phase,
    format_mode_label,
    format_model_label,
    format_number,
    get_disclaimer,
    group_findings_by_category,
    group_insights_by_kind,
    group_pipeline_trials_by_phase,
    has_insights,
    image_caption_text,
    load_header_image_data_uri,
    load_image_data_uri,
    partition_charts,
    partition_images,
    section_status_note,
    sort_approvals_newest_first,
    source_tags,
    total_funded_amount,
)
from aims.render.svg_charts import chart_to_svg


@dataclass(slots=True)
class _ImageVM:
    src: str
    alt: str
    caption: str
    credit: str
    license: str
    license_url: str | None
    source_url: str


@dataclass(slots=True)
class _ChartVM:
    id: str
    title: str
    subtitle: str
    source_note: str
    svg: str


@dataclass(slots=True)
class _InsightVM:
    title: str
    text: str
    citations: list[int]
    unverified: bool


@dataclass(slots=True)
class _InsightGroupVM:
    kind: str
    label: str
    items: list[_InsightVM]


@dataclass(slots=True)
class _FindingVM:
    title: str
    summary: str
    details: list[str]
    evidence_level: str
    evidence_label: str
    citations: list[int]
    unverified: bool


@dataclass(slots=True)
class _CategoryGroupVM:
    label: str | None
    findings: list[_FindingVM]


@dataclass(slots=True)
class _SectionVM:
    anchor: str
    key: str
    title: str
    description: str
    summary: str
    status: str
    status_note: str | None
    charts: list[_ChartVM]
    images: list[_ImageVM]
    groups: list[_CategoryGroupVM]
    has_findings: bool


@dataclass(slots=True)
class _GeneVM:
    symbol: str
    name: str
    score: str
    ensembl_id: str
    url: str


@dataclass(slots=True)
class _DrugVM:
    name: str
    drug_type: str
    mechanism: str
    max_phase: str
    target: str
    indication: str
    url: str


@dataclass(slots=True)
class _AdverseEventVM:
    term: str
    count: str


@dataclass(slots=True)
class _PatientResourceVM:
    title: str
    summary: str
    url: str


@dataclass(slots=True)
class _PipelineTrialVM:
    nct_id: str
    title: str
    interventions: str
    sponsor: str
    status: str
    completion_date: str
    results_posted: str
    url: str


@dataclass(slots=True)
class _PipelinePhaseGroupVM:
    phase: str
    trials: list[_PipelineTrialVM]


@dataclass(slots=True)
class _DrugApprovalVM:
    drug_label: str
    sponsor: str
    application_number: str
    approval_date: str
    latest_action: str
    url: str


@dataclass(slots=True)
class _FundedProjectVM:
    title: str
    organization: str
    institute: str
    fiscal_year: str
    award: str
    url: str


@dataclass(slots=True)
class _ReferenceVM:
    number: int
    id: str
    kind: str
    title: str
    url: str
    authors: str
    journal: str | None
    year: int | None
    tags: list[str]


@lru_cache(maxsize=1)
def _get_jinja_env() -> Environment:
    return Environment(
        loader=PackageLoader("aims.render", "templates"),
        autoescape=select_autoescape(
            enabled_extensions=("html", "htm", "xml", "j2"),
            default_for_string=True,
            default=True,
        ),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def _build_image_vm(image: ReportImage, report_dir: Path | None) -> _ImageVM | None:
    data_uri = load_image_data_uri(image, report_dir)
    if not data_uri:
        return None
    caption = image_caption_text(image)
    return _ImageVM(
        src=data_uri,
        alt=caption,
        caption=caption,
        credit=(image.credit or "").strip(),
        license=(image.license or "").strip(),
        license_url=image.license_url,
        source_url=(image.source_url or "").strip(),
    )


def _build_chart_vm(chart: Chart) -> _ChartVM:
    return _ChartVM(
        id=chart.id,
        title=chart.title,
        subtitle=chart.subtitle,
        source_note=chart.source_note,
        svg=chart_to_svg(chart, width=720, height=340, theme="light"),
    )


def _build_reference_vms(sources: list[Source]) -> list[_ReferenceVM]:
    return [
        _ReferenceVM(
            number=idx,
            id=src.id,
            kind=src.kind,
            title=src.title,
            url=src.url,
            authors=format_authors_short(src.authors),
            journal=src.journal,
            year=src.year,
            tags=source_tags(src),
        )
        for idx, src in enumerate(sources, start=1)
    ]


def render_html(report: Report, report_dir: Path | None = None) -> str:
    """Render a Report into a standalone, self-contained HTML5 document."""
    ordered_sources, citation_index = build_citation_index(report)
    c_rows = compound_rows(report.compound)
    disclaimer_paragraphs = [p.strip() for p in get_disclaimer(report).split("\n\n") if p.strip()]

    hero_img_model, inline_images_map, gallery_models = partition_images(report)
    hero_vm = _build_image_vm(hero_img_model, report_dir) if hero_img_model else None
    header_data_uri = hero_vm.src if hero_vm else load_header_image_data_uri()
    gallery_vms = [
        vm for img in gallery_models if (vm := _build_image_vm(img, report_dir)) is not None
    ]

    report_charts, section_charts_map = partition_charts(report)
    report_chart_vms = [_build_chart_vm(c) for c in report_charts]

    insights_headline = (
        (report.insights.headline or "").strip() if report.insights is not None else ""
    )
    insight_groups_vm = [
        _InsightGroupVM(
            kind=kind,
            label=label,
            items=[
                _InsightVM(
                    title=item.title,
                    text=item.text,
                    citations=citation_numbers(item.source_ids, citation_index),
                    unverified=item.unverified,
                )
                for item in items
            ],
        )
        for kind, label, items in group_insights_by_kind(report.insights)
    ]

    section_vms: list[_SectionVM] = []
    for idx, section in enumerate(report.sections, start=1):
        grouped = group_findings_by_category(section.findings)
        groups_vm = [
            _CategoryGroupVM(
                label=cat_label,
                findings=[
                    _FindingVM(
                        title=f.title,
                        summary=f.summary,
                        details=list(f.details),
                        evidence_level=f.evidence_level.value,
                        evidence_label=evidence_label(f.evidence_level),
                        citations=citation_numbers(f.source_ids, citation_index),
                        unverified=f.unverified,
                    )
                    for f in items
                ],
            )
            for cat_label, items in grouped
        ]
        sec_charts = [_build_chart_vm(c) for c in section_charts_map.get(section.key, [])]
        sec_images = [
            vm
            for img in inline_images_map.get(section.key, [])
            if (vm := _build_image_vm(img, report_dir)) is not None
        ]
        section_vms.append(
            _SectionVM(
                anchor=f"section-{idx}-{section.key}",
                key=section.key,
                title=section.title,
                description=section.description,
                summary=section.summary,
                status=section.status,
                status_note=section_status_note(section),
                charts=sec_charts,
                images=sec_images,
                groups=groups_vm,
                has_findings=bool(section.findings),
            )
        )

    gene_vms = [
        _GeneVM(
            symbol=g.symbol,
            name=g.name or "—",
            score=f"{g.score:.2f}",
            ensembl_id=g.ensembl_id or "—",
            url=g.url,
        )
        for g in report.gene_associations
    ]

    drug_vms = [
        _DrugVM(
            name=d.name,
            drug_type=d.drug_type or "—",
            mechanism=d.mechanism or "—",
            max_phase=format_max_phase(d.max_phase),
            target=d.target or "—",
            indication=d.indication or "—",
            url=d.url,
        )
        for d in report.known_drugs
    ]

    adverse_event_vms = [
        _AdverseEventVM(term=ae.term, count=format_number(float(ae.count)))
        for ae in report.adverse_events
    ]

    patient_resource_vms = [
        _PatientResourceVM(title=r.title, summary=r.summary, url=r.url)
        for r in report.patient_resources
    ]

    pipeline_groups_vm = [
        _PipelinePhaseGroupVM(
            phase=phase_label,
            trials=[
                _PipelineTrialVM(
                    nct_id=pt.nct_id,
                    title=pt.title,
                    interventions=", ".join(pt.interventions) if pt.interventions else "—",
                    sponsor=pt.sponsor or "—",
                    status=pt.status or "—",
                    completion_date=pt.completion_date or "—",
                    results_posted="Yes" if pt.has_results else "No",
                    url=pt.url,
                )
                for pt in trials_in_phase
            ],
        )
        for phase_label, trials_in_phase in group_pipeline_trials_by_phase(report.pipeline_trials)
    ]

    approval_vms: list[_DrugApprovalVM] = []
    for app in sort_approvals_newest_first(report.approvals):
        brand = app.brand_name.strip()
        generic = app.generic_name.strip()
        drug_label = f"{brand} ({generic})" if brand and generic else brand or generic or "—"
        latest = app.latest_action.strip()
        if app.latest_action_date:
            latest = f"{latest} ({app.latest_action_date})" if latest else app.latest_action_date
        approval_vms.append(
            _DrugApprovalVM(
                drug_label=drug_label,
                sponsor=app.sponsor or "—",
                application_number=app.application_number,
                approval_date=app.approval_date or "—",
                latest_action=latest or "—",
                url=app.url,
            )
        )

    funded_total_usd = total_funded_amount(report.funded_projects, report.funding_by_year)
    funded_total_label = format_currency_compact(funded_total_usd) if funded_total_usd > 0 else ""
    funded_project_vms = [
        _FundedProjectVM(
            title=p.title,
            organization=p.organization or "—",
            institute=p.institute or "—",
            fiscal_year=str(p.fiscal_year) if p.fiscal_year is not None else "—",
            award=format_currency_compact(p.award_amount),
            url=p.url,
        )
        for p in report.funded_projects
    ]

    references_vm = _build_reference_vms(ordered_sources)
    stats = report.stats
    stat_items = [
        ("Sections", f"{stats.sections_total or len(report.sections)}"),
        ("Completed OK", f"{stats.sections_ok}"),
        ("Evidence-Only", f"{stats.sections_evidence_only}"),
        ("Refused / Error", f"{stats.sections_refused + stats.sections_error}"),
        ("Sources", f"{stats.sources_count or len(ordered_sources)}"),
        ("Findings", f"{stats.findings_count}"),
        ("Unverified", f"{stats.unverified_findings_count}"),
        ("Clinical Trials", f"{stats.trials_count or len(report.trials)}"),
        ("Elapsed", f"{stats.elapsed_seconds:.2f}s"),
    ]

    template = _get_jinja_env().get_template("report.html.j2")
    return template.render(
        report=report,
        mode_label=format_mode_label(report),
        date_label=format_generated_date(report),
        model_label=format_model_label(report),
        header_data_uri=header_data_uri,
        hero_image=hero_vm,
        has_insights=has_insights(report),
        insights_headline=insights_headline,
        insight_groups=insight_groups_vm,
        key_numbers=report.key_numbers,
        report_charts=report_chart_vms,
        patient_resources=patient_resource_vms,
        medlineplus_credit=MEDLINEPLUS_CREDIT,
        sections=section_vms,
        pipeline_groups=pipeline_groups_vm,
        pipeline_count=len(report.pipeline_trials),
        pipeline_caveat=PIPELINE_CAVEAT,
        approvals=approval_vms,
        fda_approvals_caveat=FDA_APPROVALS_CAVEAT,
        funded_projects=funded_project_vms,
        funded_total_label=funded_total_label,
        compound_rows=c_rows,
        gene_associations=gene_vms,
        known_drugs=drug_vms,
        adverse_events=adverse_event_vms,
        faers_caveat=FAERS_CAVEAT,
        gallery_images=gallery_vms,
        references=references_vm,
        stat_items=stat_items,
        disclaimer_paragraphs=disclaimer_paragraphs,
    )
