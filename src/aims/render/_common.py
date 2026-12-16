"""Shared formatting, chart palette, image, and citation-indexing helpers for report renderers."""

from __future__ import annotations

import base64
import math
from datetime import UTC
from importlib import resources
from pathlib import Path
from typing import Any

from aims.models import (
    DISCLAIMER,
    Chart,
    DrugApproval,
    EvidenceLevel,
    Finding,
    FundedProject,
    Insight,
    InsightKind,
    Insights,
    PipelineTrial,
    Report,
    ReportImage,
    Section,
    Source,
)

CATEGORICAL_COLORS: tuple[str, ...] = (
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
)

EVIDENCE_CHART_COLORS: tuple[str, ...] = (
    "#10b981",  # established
    "#257de0",  # emerging
    "#d28e05",  # speculative
    "#8b97ab",  # insufficient
)

_EVIDENCE_COLOR_BY_NAME: dict[str, str] = {
    "established": "#10b981",
    "emerging": "#257de0",
    "speculative": "#d28e05",
    "insufficient": "#8b97ab",
}

FAERS_CAVEAT = (
    "FAERS counts are spontaneous reports, not incidence, and do not establish causation."
)

MEDLINEPLUS_CREDIT = "MedlinePlus, U.S. National Library of Medicine"

PIPELINE_CAVEAT = (
    "Listing a trial is not an endorsement; ask a clinician before considering enrolment."
)

FDA_APPROVALS_CAVEAT = (
    "U.S. FDA records only; approval for one use does not mean approval for this condition."
)

INSIGHT_KIND_ORDER: tuple[InsightKind, ...] = (
    "takeaway",
    "breakthrough",
    "practice_point",
    "controversy",
    "open_question",
    "on_the_horizon",
)

INSIGHT_KIND_LABELS: dict[InsightKind, str] = {
    "takeaway": "Key takeaways",
    "breakthrough": "Breakthroughs",
    "practice_point": "Practice points",
    "controversy": "Controversies",
    "open_question": "Open questions",
    "on_the_horizon": "On the horizon",
}

STUDY_TYPE_LABELS: dict[str, str] = {
    "guideline": "Guideline",
    "meta_analysis": "Meta-analysis",
    "systematic_review": "Systematic review",
    "rct": "Randomized controlled trial",
    "clinical_trial": "Clinical trial",
    "observational": "Observational study",
    "review": "Review",
    "case_report": "Case report",
    "preprint": "Preprint",
    "other": "Other",
}

EVIDENCE_LABELS: dict[EvidenceLevel, str] = {
    EvidenceLevel.established: "Established",
    EvidenceLevel.emerging: "Emerging",
    EvidenceLevel.speculative: "Speculative",
    EvidenceLevel.insufficient: "Insufficient",
}

CATEGORY_LABELS: dict[str, str] = {
    "rx": "Prescription (Rx)",
    "otc": "Over-the-Counter (OTC)",
    "vitamins": "Vitamins & Supplements",
    "surgery": "Surgery & Procedures",
    "genetics": "Genetics & Biomarkers",
    "nutritional": "Nutritional & Dietary",
    "alternative": "Alternative & Complementary",
    "homeopathic": "Homeopathic",
    "lifestyle": "Lifestyle & Behavioral",
    "biologics": "Biologics & Immunotherapy",
}

COMPOUND_FIELD_LABELS: tuple[tuple[str, str], ...] = (
    ("cid", "PubChem CID"),
    ("name", "Compound Name"),
    ("formula", "Molecular Formula"),
    ("weight", "Molecular Weight"),
    ("iupac_name", "IUPAC Name"),
    ("smiles", "Canonical SMILES"),
    ("description", "Description"),
    ("url", "PubChem Record"),
)

_MIME_BY_SUFFIX: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
}


def series_color(chart: Chart, index: int, series_name: str = "") -> str:
    """Return the fixed hex colour for a series or slice."""
    if chart.id == "evidence_levels":
        key = series_name.strip().lower()
        if key in _EVIDENCE_COLOR_BY_NAME:
            return _EVIDENCE_COLOR_BY_NAME[key]
        return EVIDENCE_CHART_COLORS[index % len(EVIDENCE_CHART_COLORS)]
    return CATEGORICAL_COLORS[index % len(CATEGORICAL_COLORS)]


def format_number(value: float) -> str:
    """Format a chart or table number with thousands separators and minimal decimals."""
    if not math.isfinite(value):
        return "0"
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    if abs(value) >= 100:
        return f"{value:,.1f}".rstrip("0").rstrip(".")
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def nice_ticks(max_val: float, target_count: int = 5) -> list[float]:
    """Compute nice round tick values from 0 up to >= max_val."""
    if not math.isfinite(max_val) or max_val <= 0:
        return [0.0, 1.0]
    rough_step = max_val / max(target_count - 1, 1)
    exponent = math.floor(math.log10(rough_step))
    magnitude = 10.0**exponent
    residual = rough_step / magnitude
    if residual <= 1.0:
        nice_step = 1.0 * magnitude
    elif residual <= 2.0:
        nice_step = 2.0 * magnitude
    elif residual <= 2.5:
        nice_step = 2.5 * magnitude
    elif residual <= 5.0:
        nice_step = 5.0 * magnitude
    else:
        nice_step = 10.0 * magnitude

    ticks: list[float] = [0.0]
    cur = nice_step
    while cur < max_val - 1e-9 and len(ticks) < 12:
        ticks.append(round(cur, 10))
        cur += nice_step
    ticks.append(round(cur, 10))
    return ticks


def truncate_label(text: str, max_chars: int = 20) -> str:
    """Truncate a long chart label with an ellipsis."""
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(max_chars - 1, 1)].rstrip() + "\u2026"


def get_disclaimer(report: Report) -> str:
    """Return the report disclaimer, falling back to the package default."""
    text = (report.disclaimer or "").strip()
    return text or DISCLAIMER


def format_model_label(report: Report) -> str:
    """Format provider/model metadata or the evidence-only label."""
    provider = (report.provider or "").strip()
    model = (report.model or "").strip() if report.model else ""
    if not provider or provider.lower() == "none":
        if model:
            return model
        return "Evidence-only (no LLM)"
    if model:
        return f"{provider} / {model}"
    return provider


def format_generated_date(report: Report) -> str:
    """Format the report timestamp as a readable UTC string."""
    dt = report.generated_at
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def format_mode_label(report: Report) -> str:
    """Return a display-friendly mode label."""
    raw = report.mode.value if hasattr(report.mode, "value") else str(report.mode)
    return raw.capitalize()


def build_citation_index(report: Report) -> tuple[list[Source], dict[str, int]]:
    """Return sources in stable citation order alongside a 1-based ID-to-number map."""
    ordered_sources: list[Source] = []
    index: dict[str, int] = {}
    for sid in report.ordered_source_ids():
        src = report.sources.get(sid)
        if src is not None:
            index[sid] = len(ordered_sources) + 1
            ordered_sources.append(src)
    return ordered_sources, index


def citation_numbers(source_ids: list[str], index: dict[str, int]) -> list[int]:
    """Resolve source IDs to deduplicated 1-based citation numbers."""
    nums: list[int] = []
    seen: set[int] = set()
    for sid in source_ids:
        num = index.get(sid)
        if num is not None and num not in seen:
            nums.append(num)
            seen.add(num)
    return nums


def study_type_label(study_type: str | None) -> str | None:
    """Return a human-readable study-type label, or None if unset."""
    if not study_type:
        return None
    key = study_type.strip().lower()
    if not key:
        return None
    return STUDY_TYPE_LABELS.get(key, key.replace("_", " ").capitalize())


def source_tags(src: Source) -> list[str]:
    """Return concise metadata tags for a reference (study type, preprint, open access, cited by N)."""
    tags: list[str] = []
    st_label = study_type_label(src.study_type)
    if st_label:
        tags.append(st_label)
    if src.is_preprint and (not st_label or st_label.lower() != "preprint"):
        tags.append("preprint")
    if src.open_access:
        tags.append("open access")
    if src.cited_by is not None and src.cited_by > 0:
        tags.append(f"cited by {src.cited_by:,}")
    return tags


def format_currency_compact(amount: int | float | None) -> str:
    """Format a USD dollar amount compactly (e.g. $1.2M, $450K)."""
    if amount is None:
        return "N/A"
    val = float(amount)
    if not math.isfinite(val):
        return "N/A"
    abs_val = abs(val)
    sign = "-" if val < 0 else ""
    if abs_val >= 1_000_000_000:
        num = f"{abs_val / 1_000_000_000:.1f}".rstrip("0").rstrip(".")
        return f"{sign}${num}B"
    if abs_val >= 1_000_000:
        num = f"{abs_val / 1_000_000:.1f}".rstrip("0").rstrip(".")
        return f"{sign}${num}M"
    if abs_val >= 1_000:
        num = f"{abs_val / 1_000:.1f}".rstrip("0").rstrip(".")
        return f"{sign}${num}K"
    return f"{sign}${int(round(abs_val)):,}"


def total_funded_amount(
    projects: list[FundedProject],
    funding_by_year: dict[int, int] | None = None,
) -> int:
    """Compute total NIH funding in USD from funding_by_year or individual project awards."""
    if funding_by_year:
        total = sum(v for v in funding_by_year.values() if v and v > 0)
        if total > 0:
            return total
    return sum(p.award_amount for p in projects if p.award_amount and p.award_amount > 0)


_PHASE_RANK: dict[str, int] = {
    "phase 3": 0,
    "phase 2/3": 1,
    "phase 2/phase 3": 1,
    "phase 2": 2,
    "phase 4": 3,
    "phase 1/2": 4,
    "phase 1/phase 2": 4,
    "phase 1": 5,
    "early phase 1": 6,
}


def group_pipeline_trials_by_phase(
    trials: list[PipelineTrial],
) -> list[tuple[str, list[PipelineTrial]]]:
    """Group pipeline trials by phase with Phase 3 first."""
    if not trials:
        return []
    buckets: dict[str, list[PipelineTrial]] = {}
    for trial in trials:
        label = (trial.phase or "").strip() or "Other / Unspecified"
        buckets.setdefault(label, []).append(trial)

    def _sort_key(item: tuple[str, list[PipelineTrial]]) -> tuple[int, str]:
        label = item[0]
        rank = _PHASE_RANK.get(label.lower(), 99)
        return (rank, label.lower())

    return sorted(buckets.items(), key=_sort_key)


def sort_approvals_newest_first(approvals: list[DrugApproval]) -> list[DrugApproval]:
    """Return FDA approvals sorted newest first by approval date (falling back to latest action)."""
    return sorted(
        approvals,
        key=lambda a: (a.approval_date or a.latest_action_date or "", a.application_number),
        reverse=True,
    )


def format_authors_short(authors: list[str]) -> str:
    """Format an author list in concise biomedical short form."""
    clean = [a.strip() for a in authors if a and a.strip()]
    if not clean:
        return ""
    if len(clean) <= 3:
        return ", ".join(clean)
    return f"{', '.join(clean[:3])} et al."


def format_category_label(category: str) -> str:
    """Convert a category slug into a display heading."""
    key = category.strip().lower()
    if key in CATEGORY_LABELS:
        return CATEGORY_LABELS[key]
    return key.replace("_", " ").replace("-", " ").title()


def format_max_phase(max_phase: float | None) -> str:
    """Format a drug clinical trial maximum phase value."""
    if max_phase is None:
        return "N/A"
    if abs(max_phase - round(max_phase)) < 1e-9:
        return f"Phase {int(round(max_phase))}"
    return f"Phase {max_phase:g}"


def group_findings_by_category(
    findings: list[Finding],
) -> list[tuple[str | None, list[Finding]]]:
    """Group findings by category when any finding carries a category tag."""
    if not findings:
        return []
    has_categories = any(f.category and f.category.strip() for f in findings)
    if not has_categories:
        return [(None, list(findings))]

    buckets: dict[str, list[Finding]] = {}
    uncategorized: list[Finding] = []
    for finding in findings:
        cat = finding.category.strip().lower() if finding.category else ""
        if cat:
            buckets.setdefault(cat, []).append(finding)
        else:
            uncategorized.append(finding)

    grouped: list[tuple[str | None, list[Finding]]] = [
        (format_category_label(cat), items) for cat, items in buckets.items()
    ]
    if uncategorized:
        grouped.append(("General", uncategorized))
    return grouped


def group_insights_by_kind(
    insights: Insights | None,
) -> list[tuple[InsightKind, str, list[Insight]]]:
    """Group report-level insights in canonical display order."""
    if insights is None or not insights.items:
        return []
    buckets: dict[InsightKind, list[Insight]] = {kind: [] for kind in INSIGHT_KIND_ORDER}
    for item in insights.items:
        if item.kind in buckets:
            buckets[item.kind].append(item)
    return [
        (kind, INSIGHT_KIND_LABELS[kind], buckets[kind])
        for kind in INSIGHT_KIND_ORDER
        if buckets[kind]
    ]


def has_insights(report: Report) -> bool:
    """Return True if the report has a headline or at least one insight item."""
    if report.insights is None:
        return False
    return bool((report.insights.headline or "").strip() or report.insights.items)


def partition_charts(report: Report) -> tuple[list[Chart], dict[str, list[Chart]]]:
    """Split charts into report-level charts and section-keyed charts."""
    section_keys = {s.key for s in report.sections}
    top_level: list[Chart] = []
    by_section: dict[str, list[Chart]] = {}
    for chart in report.charts:
        if chart.section_key and chart.section_key in section_keys:
            by_section.setdefault(chart.section_key, []).append(chart)
        else:
            top_level.append(chart)
    return top_level, by_section


def partition_images(
    report: Report,
) -> tuple[ReportImage | None, dict[str, list[ReportImage]], list[ReportImage]]:
    """Split report images into (hero, inline_by_section, gallery)."""
    section_keys = {s.key for s in report.sections}
    hero: ReportImage | None = None
    inline_by_section: dict[str, list[ReportImage]] = {}
    gallery: list[ReportImage] = []

    for img in report.images:
        if img.role == "hero" and hero is None:
            hero = img
        elif img.role == "inline" and img.section_key and img.section_key in section_keys:
            inline_by_section.setdefault(img.section_key, []).append(img)
        else:
            gallery.append(img)
    return hero, inline_by_section, gallery


def resolve_image_path(image: ReportImage, report_dir: Path | None) -> Path | None:
    """Resolve a ReportImage's local file path inside report_dir/images/, or None if unavailable."""
    if report_dir is None or not image.filename:
        return None
    name = Path(image.filename).name
    if not name:
        return None
    candidate = Path(report_dir) / "images" / name
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        return None
    return None


def image_caption_text(image: ReportImage) -> str:
    """Return the best human-readable caption/alt text for a ReportImage."""
    return (image.caption or "").strip() or (image.title or "").strip() or image.id


def load_image_data_uri(image: ReportImage, report_dir: Path | None) -> str | None:
    """Read a local ReportImage and return it as a base64 data URI, or None if unavailable."""
    img_path = resolve_image_path(image, report_dir)
    if img_path is None:
        return None
    try:
        raw = img_path.read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    mime = (image.mime or "").strip()
    if not mime:
        mime = _MIME_BY_SUFFIX.get(img_path.suffix.lower(), "image/png")
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def section_status_note(section: Section) -> str | None:
    """Return a plain-language status note for non-ok sections."""
    if section.status == "evidence_only":
        return (
            "Evidence-only mode: no LLM synthesis was performed for this section; "
            "retrieved biomedical records are listed directly."
        )
    if section.status == "refused":
        detail = f" ({section.error})" if section.error else ""
        return f"Language model declined to synthesize this section{detail}."
    if section.status == "error":
        detail = f": {section.error}" if section.error else "."
        return f"An error occurred while generating this section{detail}"
    return None


def evidence_label(level: EvidenceLevel) -> str:
    """Return the human-readable evidence level name."""
    return EVIDENCE_LABELS.get(level, str(level).capitalize())


def compound_rows(compound: dict[str, Any] | None) -> list[tuple[str, str]]:
    """Flatten a report.compound dictionary into ordered (label, value) rows."""
    if not compound:
        return []
    rows: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    for key, label in COMPOUND_FIELD_LABELS:
        seen_keys.add(key)
        val = compound.get(key)
        if val is None or val == "":
            continue
        text = str(val).strip()
        if not text:
            continue
        if key == "weight" and "g/mol" not in text.lower():
            text = f"{text} g/mol"
        rows.append((label, text))

    for key, val in compound.items():
        if key in seen_keys or val is None or val == "":
            continue
        text = str(val).strip()
        if text:
            rows.append((key.replace("_", " ").title(), text))
    return rows


def load_header_image_bytes() -> bytes | None:
    """Load the packaged header.jpg bytes via importlib.resources."""
    try:
        asset = resources.files("aims.assets").joinpath("header.jpg")
        return asset.read_bytes()
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        return None


def load_header_image_data_uri() -> str | None:
    """Return the packaged header image encoded as a base64 data URI."""
    raw = load_header_image_bytes()
    if not raw:
        return None
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"
