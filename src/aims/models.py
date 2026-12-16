"""Core Pydantic data models for A.I. Medical Scientist."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

DISCLAIMER = (
    "This system / code is intended to serve as a supplementary resource for medical "
    "professionals, researchers, and individuals interested in obtaining a broad overview "
    "of diseases and related treatments. It should not be used as a substitute for "
    "professional medical advice, diagnosis, or treatment. The data and analysis provided "
    "by this automated platform are sourced from Large Language Models and curated "
    "databases, and while we strive for accuracy, we cannot guarantee the completeness or "
    "timeliness of the information presented.\n\n"
    "Users are advised to consult qualified healthcare providers for personalized medical "
    "advice and treatment. We disclaim any liability for any damages or adverse effects "
    "arising from the use or reliance on the information provided by this system. "
    "Furthermore, the system does not endorse any specific medication, treatment, or "
    "therapy, and the inclusion of such information does not imply its effectiveness or "
    "suitability for any particular condition or individual.\n\n"
    "By using this system, you acknowledge and agree to these limitations and assume all "
    "responsibility and risk associated with the use of the information provided."
)


class Mode(StrEnum):
    """Report research mode."""

    medical = "medical"
    research = "research"


class EvidenceLevel(StrEnum):
    """Strength of supporting biomedical evidence."""

    established = "established"
    emerging = "emerging"
    speculative = "speculative"
    insufficient = "insufficient"


class Source(BaseModel):
    """A single retrieved evidence record from a public biomedical database."""

    id: str
    kind: Literal[
        "pubmed",
        "clinicaltrials",
        "openfda",
        "pubchem",
        "europepmc",
        "opentargets",
        "faers",
        "wikipedia",
        "drugsfda",
        "nih_reporter",
        "medlineplus",
    ]
    title: str
    url: str
    year: int | None = None
    journal: str | None = None
    authors: list[str] = Field(default_factory=list)
    snippet: str = ""
    publication_types: list[str] = Field(default_factory=list)
    cited_by: int | None = None
    is_preprint: bool = False
    open_access: bool = False
    # Normalised study design derived from publication_types (see aims.study_types):
    # guideline | meta_analysis | systematic_review | rct | clinical_trial | observational |
    # review | case_report | preprint | other
    study_type: str | None = None


class FindingDraft(BaseModel):
    """Structured finding produced by an LLM before citation validation."""

    title: str = Field(description="Concise heading for this finding.")
    summary: str = Field(description="Clear, evidence-grounded summary of the finding.")
    details: list[str] = Field(
        default_factory=list,
        description="Supporting bullet points grounded strictly in the provided sources.",
    )
    evidence_level: EvidenceLevel = Field(
        description="Honest grading of the evidence strength: established, emerging, speculative, or insufficient."
    )
    category: str | None = Field(
        default=None,
        description="Optional category tag (e.g., rx, vitamins, surgery, genetics, nutritional, alternative, homeopathic).",
    )
    source_ids: list[str] = Field(
        default_factory=list,
        description="Exact source IDs from the provided source block that support this finding.",
    )


class SectionDraft(BaseModel):
    """Structured section synthesis returned by an LLM provider."""

    summary: str = Field(description="Concise synthesis paragraph for the section.")
    findings: list[FindingDraft] = Field(
        default_factory=list,
        description="List of evidence-backed findings.",
    )


class Finding(BaseModel):
    """Validated finding included in a report section."""

    title: str
    summary: str
    details: list[str] = Field(default_factory=list)
    evidence_level: EvidenceLevel = EvidenceLevel.emerging
    category: str | None = None
    source_ids: list[str] = Field(default_factory=list)
    unverified: bool = False


SectionStatus = Literal["ok", "evidence_only", "error", "refused"]


class Section(BaseModel):
    """A completed report section."""

    key: str
    title: str
    description: str
    summary: str = ""
    findings: list[Finding] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    status: SectionStatus = "ok"
    error: str | None = None


class Trial(BaseModel):
    """A clinical study record from ClinicalTrials.gov v2."""

    nct_id: str
    title: str
    status: str = "UNKNOWN"
    phases: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    interventions: list[str] = Field(default_factory=list)
    summary: str = ""
    url: str


InsightKind = Literal[
    "takeaway",
    "breakthrough",
    "practice_point",
    "controversy",
    "open_question",
    "on_the_horizon",
]


class InsightDraft(BaseModel):
    """One headline insight produced by an LLM from the finished sections."""

    kind: InsightKind = Field(
        description="takeaway, breakthrough, practice_point, controversy, or open_question."
    )
    title: str = Field(description="Short headline, at most ~10 words.")
    text: str = Field(description="One to three sentences grounded in the cited sources.")
    source_ids: list[str] = Field(
        default_factory=list, description="Exact source IDs supporting it."
    )


class InsightsDraft(BaseModel):
    """LLM output for the report-level insights block."""

    headline: str = Field(description="One-sentence bottom line for the whole report.")
    items: list[InsightDraft] = Field(default_factory=list)


class Insight(BaseModel):
    """A validated report-level insight shown at the top of a report."""

    kind: InsightKind
    title: str
    text: str
    source_ids: list[str] = Field(default_factory=list)
    unverified: bool = False


class Insights(BaseModel):
    """Report-level insights: bottom line plus takeaways, breakthroughs, open questions."""

    headline: str = ""
    items: list[Insight] = Field(default_factory=list)


class ReportImage(BaseModel):
    """A licensed, attributed image about the topic (Wikipedia/Wikimedia Commons, PubChem)."""

    id: str  # url-safe slug, unique within a report
    kind: Literal["wikimedia", "pubchem_structure"]
    title: str
    caption: str = ""
    credit: str = ""  # author / artist, plain text
    license: str = ""  # e.g. "CC BY-SA 4.0", "Public domain"
    license_url: str | None = None
    source_url: str  # page describing the file (Commons file page / PubChem compound page)
    remote_url: str  # direct image URL that was downloaded
    filename: str | None = (
        None  # file saved under data/<mode>/<slug>/images/, None if not downloaded
    )
    mime: str = "image/jpeg"
    width: int | None = None
    height: int | None = None
    role: Literal["hero", "inline", "gallery"] = "gallery"
    section_key: str | None = None  # section this image is placed in when role == "inline"


class ChartSeries(BaseModel):
    """One named series of numeric values aligned with Chart.categories."""

    name: str
    values: list[float]


class Chart(BaseModel):
    """Renderer-agnostic chart spec (web draws interactive SVG, PDF draws a static version)."""

    id: str
    kind: Literal["bar", "hbar", "line", "stacked_bar", "donut"]
    title: str
    subtitle: str = ""
    x_label: str = ""
    y_label: str = ""
    categories: list[str] = Field(default_factory=list)
    series: list[ChartSeries] = Field(default_factory=list)
    source_note: str = ""  # where the numbers come from + any caveat
    section_key: str | None = None  # section to show it in; None = report-level "At a glance"
    links: list[str | None] = Field(default_factory=list)  # optional URL per category


class KeyNumber(BaseModel):
    """A headline figure tile (e.g. "1,240 registered trials")."""

    label: str
    value: str
    note: str = ""


class GeneAssociation(BaseModel):
    """Disease-target association from Open Targets."""

    symbol: str
    name: str = ""
    score: float = 0.0
    ensembl_id: str = ""
    url: str = ""


class KnownDrug(BaseModel):
    """Drug with a clinical-stage link to the topic, from Open Targets."""

    name: str
    drug_type: str = ""
    mechanism: str = ""
    max_phase: float | None = None
    target: str = ""
    indication: str = ""
    url: str = ""


class DrugApproval(BaseModel):
    """An FDA approval record from openFDA Drugs@FDA (US only)."""

    application_number: str  # e.g. "NDA021743" / "BLA125057"
    brand_name: str = ""
    generic_name: str = ""
    sponsor: str = ""
    approval_date: str = ""  # ISO date "YYYY-MM-DD" of the original approval
    latest_action_date: str = ""  # ISO date of the most recent approved submission
    latest_action: str = ""  # e.g. "Supplement: Efficacy (new indication)"
    route: str = ""
    dosage_form: str = ""
    url: str = ""


class PipelineTrial(BaseModel):
    """A late-stage or actively recruiting interventional study from ClinicalTrials.gov."""

    nct_id: str
    title: str
    phase: str = ""  # "Phase 2", "Phase 2/3", "Phase 3", "Phase 4"
    status: str = ""  # RECRUITING, ACTIVE_NOT_RECRUITING, COMPLETED, ...
    interventions: list[str] = Field(default_factory=list)
    intervention_types: list[str] = Field(default_factory=list)  # DRUG, BIOLOGICAL, DEVICE, ...
    sponsor: str = ""
    start_date: str = ""
    completion_date: str = ""  # primary completion (may be estimated)
    enrollment: int | None = None
    has_results: bool = False
    countries: list[str] = Field(default_factory=list)
    url: str = ""


class FundedProject(BaseModel):
    """An NIH-funded research project from NIH RePORTER."""

    project_num: str
    title: str
    organization: str = ""
    principal_investigators: list[str] = Field(default_factory=list)
    fiscal_year: int | None = None
    award_amount: int | None = None  # US dollars for that fiscal year
    institute: str = ""  # funding NIH institute/center abbreviation
    start_date: str = ""
    end_date: str = ""
    summary: str = ""  # short abstract excerpt
    url: str = ""


class PatientResource(BaseModel):
    """A plain-language health topic page from MedlinePlus (US National Library of Medicine)."""

    title: str
    summary: str = ""
    url: str
    organization: str = "MedlinePlus"


class AdverseEventCount(BaseModel):
    """Spontaneous adverse-event report count from openFDA FAERS (not incidence, not causation)."""

    term: str
    count: int


class ChatAnswer(BaseModel):
    """Structured answer for the per-report chat."""

    answer: str = Field(description="Answer in plain Markdown, grounded in the report.")
    source_ids: list[str] = Field(
        default_factory=list,
        description="Exact source IDs from the report that support the answer.",
    )
    followups: list[str] = Field(
        default_factory=list, description="Up to three short follow-up questions."
    )
    outside_report: bool = Field(
        default=False, description="True when the report does not contain the answer."
    )


class ChatMessage(BaseModel):
    """One stored chat turn."""

    role: Literal["user", "assistant"]
    content: str
    source_ids: list[str] = Field(default_factory=list)
    followups: list[str] = Field(default_factory=list)
    provider: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ReportStats(BaseModel):
    """Summary counts and timing for a generated report."""

    sections_total: int = 0
    sections_ok: int = 0
    sections_evidence_only: int = 0
    sections_error: int = 0
    sections_refused: int = 0
    sources_count: int = 0
    findings_count: int = 0
    unverified_findings_count: int = 0
    trials_count: int = 0
    elapsed_seconds: float = 0.0


class Report(BaseModel):
    """Top-level biomedical research report."""

    topic: str
    mode: Mode
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    provider: str = "none"
    model: str | None = None
    overview: str = ""
    sections: list[Section] = Field(default_factory=list)
    sources: dict[str, Source] = Field(default_factory=dict)
    trials: list[Trial] = Field(default_factory=list)
    compound: dict[str, Any] | None = None
    insights: Insights | None = None
    images: list[ReportImage] = Field(default_factory=list)
    charts: list[Chart] = Field(default_factory=list)
    key_numbers: list[KeyNumber] = Field(default_factory=list)
    gene_associations: list[GeneAssociation] = Field(default_factory=list)
    known_drugs: list[KnownDrug] = Field(default_factory=list)
    adverse_events: list[AdverseEventCount] = Field(default_factory=list)
    approvals: list[DrugApproval] = Field(default_factory=list)
    pipeline_trials: list[PipelineTrial] = Field(default_factory=list)
    funded_projects: list[FundedProject] = Field(default_factory=list)
    funding_by_year: dict[int, int] = Field(default_factory=dict)  # fiscal year -> NIH dollars
    patient_resources: list[PatientResource] = Field(default_factory=list)
    disclaimer: str = DISCLAIMER
    stats: ReportStats = Field(default_factory=ReportStats)

    def ordered_source_ids(self) -> list[str]:
        """Return source IDs in stable citation order across sections, then remaining sources."""
        seen: list[str] = []
        seen_set: set[str] = set()
        for section in self.sections:
            for finding in section.findings:
                for sid in finding.source_ids:
                    if sid in self.sources and sid not in seen_set:
                        seen.append(sid)
                        seen_set.add(sid)
            for sid in section.source_ids:
                if sid in self.sources and sid not in seen_set:
                    seen.append(sid)
                    seen_set.add(sid)
        for sid in self.sources:
            if sid not in seen_set:
                seen.append(sid)
                seen_set.add(sid)
        return seen
