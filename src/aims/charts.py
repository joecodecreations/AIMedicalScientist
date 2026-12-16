"""Pure, renderer-agnostic chart and key-number builders for AIMS reports."""

from __future__ import annotations

from collections import Counter

from aims.config import DEFAULT_CATEGORIES
from aims.models import Chart, ChartSeries, EvidenceLevel, KeyNumber, Mode, Report
from aims.sources.clinicaltrials import PHASE_ORDER, TrialsSummary
from aims.study_types import STUDY_TYPE_LABELS, STUDY_TYPE_ORDER, classify_study_type

EVIDENCE_LEVEL_ORDER: tuple[EvidenceLevel, ...] = (
    EvidenceLevel.established,
    EvidenceLevel.emerging,
    EvidenceLevel.speculative,
    EvidenceLevel.insufficient,
)

STATUS_LABELS: dict[str, str] = {
    "RECRUITING": "Recruiting",
    "NOT_YET_RECRUITING": "Not yet recruiting",
    "ACTIVE_NOT_RECRUITING": "Active, not recruiting",
    "COMPLETED": "Completed",
    "TERMINATED": "Terminated",
    "WITHDRAWN": "Withdrawn",
    "SUSPENDED": "Suspended",
    "ENROLLING_BY_INVITATION": "Enrolling by invitation",
    "AVAILABLE": "Available",
    "NO_LONGER_AVAILABLE": "No longer available",
    "TEMPORARILY_NOT_AVAILABLE": "Temporarily unavailable",
    "APPROVED_FOR_MARKETING": "Approved for marketing",
    "WITHHELD": "Withheld",
    "UNKNOWN": "Unknown",
}

CATEGORY_LABELS: dict[str, str] = {
    "rx": "Prescription (Rx)",
    "vitamins": "Vitamins & Supplements",
    "surgery": "Surgery & Procedures",
    "genetics": "Genetics & Targeted",
    "nutritional": "Nutritional & Lifestyle",
    "alternative": "Alternative / Complementary",
    "homeopathic": "Homeopathic",
}

TREATMENT_SECTION_KEYS: frozenset[str] = frozenset(
    {"symptomatic_treatments", "curative_treatments", "preventative_measures"}
)
_DEFAULT_CATEGORY_SET: frozenset[str] = frozenset(DEFAULT_CATEGORIES)


def _human_status(raw: str) -> str:
    upper = raw.strip().upper()
    if upper in STATUS_LABELS:
        return STATUS_LABELS[upper]
    return raw.strip().replace("_", " ").capitalize() or "Unknown"


def _human_category(raw: str) -> str:
    key = raw.strip().lower()
    if key in CATEGORY_LABELS:
        return CATEGORY_LABELS[key]
    return raw.strip().replace("_", " ").title()


def _trials_source_note(summary: TrialsSummary) -> str:
    fetched = summary.fetched or sum(summary.by_phase.values()) or sum(summary.by_status.values())
    if summary.total is not None and fetched > 0 and summary.total > fetched:
        return f"ClinicalTrials.gov v2 (sample of {fetched:,} of {summary.total:,} registered studies)."
    return "ClinicalTrials.gov v2 registered studies."


def _build_publications_by_year(
    report: Report,
    publications_by_year: dict[int, int] | None,
    section_keys: set[str],
) -> Chart | None:
    if not publications_by_year:
        return None
    non_zero = sum(1 for count in publications_by_year.values() if count > 0)
    if non_zero < 2:
        return None
    years = sorted(publications_by_year)
    return Chart(
        id="publications_by_year",
        kind="line",
        title="PubMed Publications by Year",
        subtitle=f'PubMed indexed records matching "{report.topic}"',
        x_label="Publication year",
        y_label="Indexed records",
        categories=[str(y) for y in years],
        series=[
            ChartSeries(
                name="Publications",
                values=[float(publications_by_year[y]) for y in years],
            )
        ],
        source_note="PubMed, count of indexed records per publication year; the current year is incomplete",
        section_key="recent_research" if "recent_research" in section_keys else None,
    )


def _build_trials_by_phase(trials_summary: TrialsSummary | None) -> Chart | None:
    if trials_summary is None or not trials_summary.by_phase:
        return None
    ordered_keys = [p for p in PHASE_ORDER if trials_summary.by_phase.get(p, 0) > 0]
    extras = [
        p for p, count in trials_summary.by_phase.items() if p not in PHASE_ORDER and count > 0
    ]
    phases = ordered_keys + sorted(extras)
    if len(phases) < 2:
        return None
    return Chart(
        id="trials_by_phase",
        kind="bar",
        title="Clinical Trials by Phase",
        subtitle="Distribution of registered studies across clinical development phases",
        x_label="Phase",
        y_label="Studies",
        categories=phases,
        series=[
            ChartSeries(
                name="Studies",
                values=[float(trials_summary.by_phase[p]) for p in phases],
            )
        ],
        source_note=_trials_source_note(trials_summary),
        section_key="clinical_trials",
    )


def _build_trials_by_status(trials_summary: TrialsSummary | None) -> Chart | None:
    if trials_summary is None or not trials_summary.by_status:
        return None
    ranked = sorted(
        ((k, v) for k, v in trials_summary.by_status.items() if v > 0),
        key=lambda item: (-item[1], item[0]),
    )[:8]
    if len(ranked) < 2:
        return None
    return Chart(
        id="trials_by_status",
        kind="hbar",
        title="Clinical Trials by Recruitment Status",
        subtitle="Top study statuses on ClinicalTrials.gov",
        x_label="Studies",
        y_label="Status",
        categories=[_human_status(status) for status, _ in ranked],
        series=[
            ChartSeries(
                name="Studies",
                values=[float(count) for _, count in ranked],
            )
        ],
        source_note=_trials_source_note(trials_summary),
        section_key="clinical_trials",
    )


def _build_evidence_levels(report: Report) -> Chart | None:
    sections_with_findings = [s for s in report.sections if s.findings]
    if len(sections_with_findings) < 2:
        return None
    categories = [s.title for s in sections_with_findings]
    series: list[ChartSeries] = []
    for level in EVIDENCE_LEVEL_ORDER:
        values = [
            float(sum(1 for f in section.findings if f.evidence_level == level))
            for section in sections_with_findings
        ]
        series.append(ChartSeries(name=level.value, values=values))
    return Chart(
        id="evidence_levels",
        kind="stacked_bar",
        title="Evidence Strength by Section",
        subtitle="Count of synthesized findings graded by evidence level",
        x_label="Section",
        y_label="Findings",
        categories=categories,
        series=series,
        source_note="Evidence grades assigned during report synthesis (established, emerging, speculative, insufficient).",
        section_key=None,
    )


def _build_findings_by_category(report: Report) -> Chart | None:
    counts: Counter[str] = Counter()
    other_count = 0
    for section in report.sections:
        if section.key not in TREATMENT_SECTION_KEYS:
            continue
        for finding in section.findings:
            if finding.category and finding.category.strip():
                cat = finding.category.strip().lower()
                if cat in _DEFAULT_CATEGORY_SET:
                    counts[cat] += 1
                else:
                    other_count += 1
    ranked = sorted(
        ((cat, cnt) for cat, cnt in counts.items() if cnt > 0),
        key=lambda item: (-item[1], item[0]),
    )
    if other_count > 0:
        ranked.append(("other", other_count))
    if len(ranked) < 2:
        return None
    return Chart(
        id="findings_by_category",
        kind="hbar",
        title="Findings by Treatment Category",
        subtitle="Distribution of categorized findings across treatment sections",
        x_label="Findings",
        y_label="Category",
        categories=[_human_category(cat) for cat, _ in ranked],
        series=[
            ChartSeries(
                name="Findings",
                values=[float(cnt) for _, cnt in ranked],
            )
        ],
        source_note="Counts of categorized findings across treatment sections in this report.",
        section_key=None,
    )


def _build_sources_by_year(report: Report) -> Chart | None:
    ref_year = report.generated_at.year
    cutoff = ref_year - 15
    older_bucket = f"≤{cutoff}"

    older_count = 0
    recent_counts: Counter[int] = Counter()
    for src in report.sources.values():
        if src.year is None:
            continue
        if src.year <= cutoff:
            older_count += 1
        else:
            recent_counts[src.year] += 1

    categories: list[str] = []
    values: list[float] = []
    if older_count > 0:
        categories.append(older_bucket)
        values.append(float(older_count))
    for year in sorted(recent_counts):
        if recent_counts[year] > 0:
            categories.append(str(year))
            values.append(float(recent_counts[year]))

    if len(categories) < 2:
        return None
    return Chart(
        id="sources_by_year",
        kind="bar",
        title="Reviewed Sources by Publication Year",
        subtitle="Publication year distribution of sources cited in this report",
        x_label="Year",
        y_label="Sources",
        categories=categories,
        series=[ChartSeries(name="Sources", values=values)],
        source_note="Publication years of retrieved sources with dated records.",
        section_key=None,
    )


def _build_top_gene_associations(report: Report) -> Chart | None:
    ranked = sorted(
        (g for g in report.gene_associations if g.score > 0),
        key=lambda g: (-g.score, g.symbol),
    )[:12]
    if len(ranked) < 2:
        return None
    return Chart(
        id="top_gene_associations",
        kind="hbar",
        title="Top Gene & Target Associations",
        subtitle=f"Highest-scoring Open Targets associations for {report.topic}",
        x_label="Association score",
        y_label="Gene symbol",
        categories=[g.symbol for g in ranked],
        series=[
            ChartSeries(
                name="Association score",
                values=[round(float(g.score), 2) for g in ranked],
            )
        ],
        links=[g.url or None for g in ranked],
        source_note=(
            "Open Targets Platform overall association score (0–1); "
            "a score ranks evidence strength, it is not a risk estimate"
        ),
        section_key="known_genetic_markers",
    )


def _build_adverse_event_reports(report: Report) -> Chart | None:
    ranked = sorted(
        (ae for ae in report.adverse_events if ae.count > 0),
        key=lambda ae: (-ae.count, ae.term),
    )[:12]
    if len(ranked) < 2:
        return None
    return Chart(
        id="adverse_event_reports",
        kind="hbar",
        title="Most Frequently Reported Adverse Events (FAERS)",
        subtitle=f"Top MedDRA reaction terms reported with {report.topic}",
        x_label="Reports",
        y_label="Reaction term",
        categories=[ae.term for ae in ranked],
        series=[
            ChartSeries(
                name="Reports",
                values=[float(ae.count) for ae in ranked],
            )
        ],
        source_note=(
            "FDA FAERS spontaneous reports. Counts are reports, not incidence, "
            "and do not establish that the drug caused the event."
        ),
        section_key="adverse_effects",
    )


def _build_sources_by_study_type(report: Report) -> Chart | None:
    counts: Counter[str] = Counter()
    for src in report.sources.values():
        st = src.study_type or classify_study_type(
            src.publication_types, is_preprint=src.is_preprint
        )
        counts[st] += 1
    rows = [(st, counts[st]) for st in STUDY_TYPE_ORDER if counts.get(st, 0) > 0]
    if len(rows) < 2:
        return None
    return Chart(
        id="sources_by_study_type",
        kind="hbar",
        title="Sources by Study Type",
        subtitle="Breakdown of retrieved sources by normalized study design",
        x_label="Sources",
        y_label="Study type",
        categories=[STUDY_TYPE_LABELS.get(st, st) for st, _ in rows],
        series=[ChartSeries(name="Sources", values=[float(cnt) for _, cnt in rows])],
        source_note="Classified from PubMed / Europe PMC publication types and source metadata.",
        section_key=None,
    )


def _build_pipeline_by_phase(report: Report) -> Chart | None:
    if not report.pipeline_trials:
        return None
    phases = ["Phase 2", "Phase 2/3", "Phase 3"]
    recruiting_statuses = {"RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION"}
    groups = ("Recruiting", "Active", "Completed with results")
    buckets: dict[str, dict[str, int]] = {g: {p: 0 for p in phases} for g in groups}
    total = 0
    for trial in report.pipeline_trials:
        if trial.phase not in phases:
            continue
        status = (trial.status or "").strip().upper()
        if status in recruiting_statuses:
            buckets["Recruiting"][trial.phase] += 1
            total += 1
        elif status == "ACTIVE_NOT_RECRUITING":
            buckets["Active"][trial.phase] += 1
            total += 1
        elif status == "COMPLETED" and trial.has_results:
            buckets["Completed with results"][trial.phase] += 1
            total += 1
    if total == 0:
        return None
    return Chart(
        id="pipeline_by_phase",
        kind="stacked_bar",
        title="Late-Stage Clinical Pipeline by Phase",
        subtitle="Active and recently completed (with results) Phase 2/3 interventional trials",
        x_label="Phase",
        y_label="Trials",
        categories=phases,
        series=[
            ChartSeries(
                name=group,
                values=[float(buckets[group][p]) for p in phases],
            )
            for group in groups
        ],
        source_note="ClinicalTrials.gov v2 late-stage interventional pipeline (listings are not endorsements).",
        section_key="clinical_trials",
    )


def _build_nih_funding_by_year(report: Report) -> Chart | None:
    if not report.funding_by_year:
        return None
    non_zero = sum(1 for amt in report.funding_by_year.values() if amt > 0)
    if non_zero < 2:
        return None
    years = sorted(report.funding_by_year)
    return Chart(
        id="nih_funding_by_year",
        kind="bar",
        title="NIH Research Funding by Fiscal Year",
        subtitle=f'NIH awards to projects with "{report.topic}" in the title',
        x_label="Fiscal year",
        y_label="US$ millions",
        categories=[str(y) for y in years],
        series=[
            ChartSeries(
                name="NIH funding",
                values=[round(report.funding_by_year[y] / 1_000_000.0, 1) for y in years],
            )
        ],
        source_note="NIH RePORTER (US federal funding only; counts projects naming the topic in their title, so the true total is higher).",
        section_key=None,
    )


def _build_approvals_timeline(report: Report) -> Chart | None:
    if not report.approvals:
        return None
    counts: Counter[int] = Counter()
    for approval in report.approvals:
        if len(approval.approval_date) >= 4 and approval.approval_date[:4].isdigit():
            counts[int(approval.approval_date[:4])] += 1
    if not counts:
        return None
    years = sorted(counts)
    return Chart(
        id="approvals_timeline",
        kind="bar",
        title="FDA Original Drug Approvals by Year",
        subtitle="Original US FDA approval years for listed drugs",
        x_label="Approval year",
        y_label="Approvals",
        categories=[str(y) for y in years],
        series=[ChartSeries(name="Approvals", values=[float(counts[y]) for y in years])],
        source_note="openFDA Drugs@FDA (US only; FDA approval does not imply approval for this specific condition).",
        section_key="breakthroughs" if report.mode == Mode.medical else None,
    )


def build_charts(
    report: Report,
    *,
    publications_by_year: dict[int, int] | None = None,
    trials_summary: TrialsSummary | None = None,
) -> list[Chart]:
    """Build all applicable renderer-agnostic Chart specs for a report, skipping empty ones."""
    section_keys = {s.key for s in report.sections}
    candidates = [
        _build_publications_by_year(report, publications_by_year, section_keys),
        _build_trials_by_phase(trials_summary),
        _build_trials_by_status(trials_summary),
        _build_pipeline_by_phase(report),
        _build_evidence_levels(report),
        _build_sources_by_study_type(report),
        _build_findings_by_category(report),
        _build_sources_by_year(report),
        _build_nih_funding_by_year(report),
        _build_approvals_timeline(report),
        _build_top_gene_associations(report),
        _build_adverse_event_reports(report),
    ]
    return [chart for chart in candidates if chart is not None]


def build_key_numbers(
    report: Report,
    *,
    publications_total: int | None = None,
    trials_summary: TrialsSummary | None = None,
    faers_total: int | None = None,
) -> list[KeyNumber]:
    """Build headline KeyNumber tiles summarizing report scope and external database counts."""
    tiles: list[KeyNumber] = []

    if report.sources:
        tiles.append(
            KeyNumber(
                label="Sources reviewed",
                value=f"{len(report.sources):,}",
            )
        )

    findings_count = sum(len(section.findings) for section in report.sections)
    if findings_count > 0:
        tiles.append(
            KeyNumber(
                label="Findings",
                value=f"{findings_count:,}",
            )
        )

    if trials_summary is not None and trials_summary.total is not None:
        tiles.append(
            KeyNumber(
                label="Registered trials",
                value=f"{trials_summary.total:,}",
                note="ClinicalTrials.gov",
            )
        )
    elif report.trials:
        tiles.append(
            KeyNumber(
                label="Registered trials",
                value=f"{len(report.trials):,}",
                note="ClinicalTrials.gov",
            )
        )

    if publications_total is not None:
        tiles.append(
            KeyNumber(
                label="PubMed papers (last 5 yrs)",
                value=f"{publications_total:,}",
                note="Indexed PubMed records",
            )
        )

    if report.pipeline_trials:
        recruiting = sum(
            1
            for t in report.pipeline_trials
            if (t.status or "").strip().upper()
            in {"RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION"}
        )
        tiles.append(
            KeyNumber(
                label="Late-stage trials",
                value=f"{len(report.pipeline_trials):,}",
                note=f"{recruiting:,} recruiting" if recruiting else "Phase 2/3 pipeline",
            )
        )

    if report.approvals:
        distinct = {a.application_number for a in report.approvals if a.application_number}
        count = len(distinct) or len(report.approvals)
        tiles.append(
            KeyNumber(
                label="FDA-approved drugs",
                value=f"{count:,}",
                note="Drugs@FDA (US)",
            )
        )

    if report.funding_by_year:
        non_zero_years = [y for y, amt in report.funding_by_year.items() if amt > 0]
        latest_fy = max(non_zero_years) if non_zero_years else max(report.funding_by_year)
        latest_amt = report.funding_by_year[latest_fy]
        if latest_amt > 0:
            millions = latest_amt / 1_000_000.0
            tiles.append(
                KeyNumber(
                    label="NIH funding (latest FY)",
                    value=f"${millions:.1f}M",
                    note=f"FY{latest_fy}, projects naming it in the title",
                )
            )

    if report.gene_associations:
        top_gene = max(report.gene_associations, key=lambda g: g.score)
        tiles.append(
            KeyNumber(
                label="Top association",
                value=top_gene.symbol,
                note=f"Open Targets score {top_gene.score:.2f}",
            )
        )

    if faers_total is not None:
        tiles.append(
            KeyNumber(
                label="FAERS reports",
                value=f"{faers_total:,}",
                note="Spontaneous FDA reports, not incidence",
            )
        )

    return tiles[:8]
