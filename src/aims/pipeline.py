"""Async report generation orchestrator with citation validation and progress events."""

from __future__ import annotations

import asyncio
import inspect
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx

from aims.charts import build_charts, build_key_numbers
from aims.config import ReportOptions, Settings
from aims.enrich import Enrichment, assign_image_placements, gather_enrichment
from aims.insights import build_insights, fallback_insights
from aims.llm.base import LLMProvider, Refusal
from aims.models import (
    DISCLAIMER,
    EvidenceLevel,
    Finding,
    FindingDraft,
    Mode,
    Report,
    ReportStats,
    Section,
    SectionDraft,
    Source,
    Trial,
)
from aims.sections import SectionSpec, get_sections_for_mode
from aims.sources.base import DiskCache, HTTPClient
from aims.sources.clinicaltrials import ClinicalTrialsClient, trial_to_source
from aims.sources.europepmc import EuropePMCClient
from aims.sources.openalex import OpenAlexClient
from aims.sources.openfda import FDALabel, OpenFDAClient
from aims.sources.pubchem import PubChemClient, PubChemCompound
from aims.sources.pubmed import PubMedClient
from aims.study_types import classify_study_type

SYSTEM_PROMPT = """You are a careful biomedical evidence synthesizer assisting clinicians and researchers.

Rules you MUST follow without exception:
1. Ground EVERY statement strictly in the numbered sources provided in the user message. Do NOT use outside memory or invent facts, statistics, dosages, genes, or references.
2. Every finding must cite one or more source IDs copied verbatim from the provided source block (e.g., PMID:12345678, FDA:abc123:dosage, PUBCHEM:4091).
3. Grade evidence_level honestly:
   - established: supported by guidelines, FDA labeling, systematic reviews, meta-analyses, or replicated RCTs in the provided sources.
   - emerging: supported by early clinical studies, observational cohorts, or narrative reviews in the provided sources.
   - speculative: preclinical, in vitro, animal, or preliminary hypothesis-generating reports.
   - insufficient: weak, conflicting, anecdotal, or lacking controlled clinical evidence (homeopathic or alternative claims without controlled clinical evidence MUST be graded "insufficient" and explicitly stated as such).
4. If the retrieved sources do not support any finding for a requested category, omit that category rather than inventing content.
5. Never give patient-specific medical advice, personalized dosing, or treatment recommendations for an individual patient."""

EventType = Literal[
    "report_started",
    "stage",
    "context_fetched",
    "section_started",
    "sources_fetched",
    "section_done",
    "section_failed",
    "discovery",
    "counter",
    "report_done",
]


@dataclass(slots=True)
class ProgressEvent:
    """Progress notification emitted during report execution."""

    type: EventType
    message: str
    section_key: str | None = None
    section_title: str | None = None
    status: str | None = None
    sources_count: int | None = None
    completed: int = 0
    total: int = 0
    data: dict[str, Any] = field(default_factory=dict)
    ts: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "message": self.message,
            "section_key": self.section_key,
            "section_title": self.section_title,
            "status": self.status,
            "sources_count": self.sources_count,
            "completed": self.completed,
            "total": self.total,
            "data": self.data,
            "ts": self.ts,
        }


EventCallback = Callable[[ProgressEvent], None | Awaitable[None]]

SLUG_UNSAFE_RE = re.compile(r"[^a-z0-9]+")
VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,119}$")


def slugify(text: str) -> str:
    """Convert an arbitrary topic string into a filesystem-safe lowercase ASCII slug."""
    cleaned = SLUG_UNSAFE_RE.sub("-", text.lower().strip()).strip("-")
    if not cleaned:
        return "report"
    return cleaned[:120].rstrip("-") or "report"


def is_valid_slug(slug: str) -> bool:
    """Return True if slug is strictly safe and contains no path traversal characters."""
    if not slug or ".." in slug or "/" in slug or "\\" in slug:
        return False
    return bool(VALID_SLUG_RE.match(slug))


_INLINE_ID = r"(?:PMID|PMCID|NCT|FDA|FDA-APP|EPMC|NIH|OT|CID|MEDLINEPLUS|WIKI)[:\s]?[\w.:\-]*"
_INLINE_CITATION_RE = re.compile(
    rf"\s*[\(\[]\s*{_INLINE_ID}(?:\s*[,;]\s*{_INLINE_ID})*\s*[\)\]]", re.IGNORECASE
)


def strip_inline_citations(text: str) -> str:
    """Remove raw source-id parentheticals such as "(PMID:123, PMID:456)" from prose.

    Citations are carried structurally (finding.source_ids); some models also paste the ids
    into the text, which reads badly.
    """
    if not text:
        return text
    cleaned = _INLINE_CITATION_RE.sub("", text)
    return re.sub(r"\s+([.,;:])", r"\1", cleaned).strip()


def _clean_report_prose(report: Report) -> None:
    report.overview = strip_inline_citations(report.overview)
    for section in report.sections:
        section.summary = strip_inline_citations(section.summary)
        for finding in section.findings:
            finding.summary = strip_inline_citations(finding.summary)
            finding.details = [strip_inline_citations(d) for d in finding.details]
    if report.insights is not None:
        report.insights.headline = strip_inline_citations(report.insights.headline)
        for item in report.insights.items:
            item.text = strip_inline_citations(item.text)


def validate_citations(
    findings_draft: list[FindingDraft],
    valid_source_ids: set[str],
) -> list[Finding]:
    """Drop citations not present in retrieved sources and mark uncited findings as unverified."""
    validated: list[Finding] = []
    for draft in findings_draft:
        deduped: list[str] = []
        seen: set[str] = set()
        for sid in draft.source_ids:
            clean_sid = sid.strip()
            if clean_sid in valid_source_ids and clean_sid not in seen:
                deduped.append(clean_sid)
                seen.add(clean_sid)
        category = draft.category.strip().lower() if draft.category else None
        validated.append(
            Finding(
                title=draft.title.strip(),
                summary=draft.summary.strip(),
                details=[d.strip() for d in draft.details if d.strip()],
                evidence_level=draft.evidence_level,
                category=category or None,
                source_ids=deduped,
                unverified=len(deduped) == 0,
            )
        )
    return validated


def _infer_evidence_level(source: Source) -> EvidenceLevel:
    if source.is_preprint:
        return EvidenceLevel.speculative
    if source.kind in {"openfda", "pubchem"}:
        return EvidenceLevel.established
    pub_types = {pt.lower() for pt in source.publication_types}
    if pub_types & {"practice guideline", "guideline", "meta-analysis", "systematic review"}:
        return EvidenceLevel.established
    if pub_types & {"randomized controlled trial", "clinical trial", "review"}:
        return EvidenceLevel.emerging
    return EvidenceLevel.speculative


def _enforce_preprints_guardrails(sec: Section) -> Section:
    """Ensure preprint findings are at most speculative and summary notes lack of peer review."""
    for finding in sec.findings:
        if finding.evidence_level not in {EvidenceLevel.speculative, EvidenceLevel.insufficient}:
            finding.evidence_level = EvidenceLevel.speculative
    lower = sec.summary.lower()
    if "not peer reviewed" not in lower and "not peer-reviewed" not in lower:
        prefix = "Note: These preprints are not peer reviewed."
        sec.summary = f"{prefix} {sec.summary}".strip() if sec.summary else prefix
    return sec


def build_evidence_only_section(spec: SectionSpec, sources: list[Source]) -> Section:
    """Build a section listing retrieved sources and snippets with no LLM synthesis."""
    findings: list[Finding] = []
    for src in sources:
        meta_details: list[str] = []
        if src.journal:
            year_part = f" ({src.year})" if src.year else ""
            meta_details.append(f"Published in {src.journal}{year_part}")
        elif src.year:
            meta_details.append(f"Year: {src.year}")
        if src.authors:
            shown = ", ".join(src.authors[:4])
            if len(src.authors) > 4:
                shown += " et al."
            meta_details.append(f"Authors: {shown}")
        if src.publication_types:
            meta_details.append(f"Type: {', '.join(src.publication_types[:4])}")
        if src.cited_by is not None:
            meta_details.append(f"Cited {src.cited_by:,} times")
        findings.append(
            Finding(
                title=src.title,
                summary=src.snippet or "No abstract excerpt available from source.",
                details=meta_details,
                evidence_level=_infer_evidence_level(src),
                category=None,
                source_ids=[src.id],
                unverified=False,
            )
        )

    summary = (
        f"Evidence-only mode: retrieved {len(sources)} source(s) for {spec.title} without LLM synthesis."
        if sources
        else f"No matching records were retrieved for {spec.title}."
    )
    sec = Section(
        key=spec.key,
        title=spec.title,
        description=spec.description,
        summary=summary,
        findings=findings,
        source_ids=[src.id for src in sources],
        status="evidence_only",
    )
    if spec.key == "preprints":
        _enforce_preprints_guardrails(sec)
    return sec


def build_user_prompt(
    *,
    topic: str,
    mode: Mode,
    spec: SectionSpec,
    sources: list[Source],
    enabled_categories: list[str] | None,
) -> str:
    """Build a compact, structured prompt containing the section instruction and numbered sources."""
    lines = [
        f"Topic: {topic}",
        f"Mode: {mode.value}",
        f"Section: {spec.title}",
        f"Instruction: {spec.instruction}",
    ]
    if spec.categories and enabled_categories:
        active = [c for c in spec.categories if c in enabled_categories]
        if active:
            lines.append(f"Enabled categories: {', '.join(active)}")
    lines.append("")
    lines.append("Retrieved Sources (cite ONLY using the exact ID values shown):")
    for idx, src in enumerate(sources, start=1):
        meta = [f"ID: {src.id}", f"Title: {src.title}"]
        if src.year:
            meta.append(f"Year: {src.year}")
        if src.journal:
            meta.append(f"Journal: {src.journal}")
        if src.publication_types:
            meta.append(f"Types: {', '.join(src.publication_types[:3])}")
        if src.cited_by is not None:
            meta.append(f"cited {src.cited_by} times")
        if src.is_preprint:
            meta.append("PREPRINT")
        if src.open_access:
            meta.append("open access")
        lines.append(f"[{idx}] " + " | ".join(meta))
        if src.snippet:
            lines.append(f"Excerpt: {src.snippet}")
        lines.append("")
    return "\n".join(lines).strip()


async def _emit(on_event: EventCallback | None, event: ProgressEvent) -> None:
    if on_event is None:
        return
    result = on_event(event)
    if inspect.isawaitable(result):
        await result


def _save_report_json(report: Report, data_dir: Path) -> Path:
    slug = slugify(report.topic)
    out_dir = data_dir / report.mode.value / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "report.json"
    out_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return out_path


def _clean_stale_images(images_dir: Path) -> None:
    if not images_dir.is_dir():
        return
    for entry in images_dir.iterdir():
        if entry.is_file():
            try:
                entry.unlink()
            except OSError:
                continue


def _paper_detail(src: Source) -> str:
    parts: list[str] = []
    if src.journal:
        parts.append(src.journal)
    if src.year:
        parts.append(str(src.year))
    return " · ".join(parts)


async def run_report(
    topic: str,
    mode: Mode,
    options: ReportOptions,
    provider: LLMProvider | None,
    *,
    settings: Settings | None = None,
    on_event: EventCallback | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
    save: bool = True,
) -> Report:
    """Execute the full evidence-retrieval, concurrent enrichment, and optional LLM-synthesis pipeline."""
    start_time = time.monotonic()
    cfg = settings or Settings()
    clean_topic = topic.strip()
    if not clean_topic:
        raise ValueError("Topic must not be empty.")

    slug = slugify(clean_topic)
    report_dir = cfg.data_dir / mode.value / slug
    specs = get_sections_for_mode(
        mode,
        include=options.sections,
        skip=options.skip_sections,
    )
    total_sections = len(specs)
    provider_label = (
        f"{provider.name} ({provider.model})"
        if provider is not None and provider.model
        else (provider.name if provider is not None else "Evidence-only")
    )

    await _emit(
        on_event,
        ProgressEvent(
            type="report_started",
            message=f"Starting {mode.value} report for '{clean_topic}' ({total_sections} sections)",
            completed=0,
            total=total_sections,
            data={
                "topic": clean_topic,
                "mode": mode.value,
                "provider_label": provider_label,
                "sections": [{"key": s.key, "title": s.title} for s in specs],
            },
        ),
    )

    await _emit(
        on_event,
        ProgressEvent(
            type="stage",
            message="Gathering reference context",
            completed=0,
            total=total_sections,
            data={"stage": "context", "label": "Gathering reference context"},
        ),
    )

    cache = DiskCache(cfg.cache_dir, ttl_days=cfg.cache_ttl_days)
    all_sources: dict[str, Source] = {}
    collected_trials: list[Trial] = []
    fda_label: FDALabel | None = None
    compound: PubChemCompound | None = None
    completed_count = 0
    progress_lock = asyncio.Lock()

    # Running totals for counter events
    seen_source_ids: set[str] = set()
    running_findings = 0
    running_trials = 0
    running_images = 0

    async def _emit_counter() -> None:
        async with progress_lock:
            payload = {
                "sources": len(seen_source_ids),
                "findings": running_findings,
                "trials": running_trials,
                "images": running_images,
            }
            done_now = completed_count
        await _emit(
            on_event,
            ProgressEvent(
                type="counter",
                message=(
                    f"{payload['sources']} sources · {payload['findings']} findings · "
                    f"{payload['trials']} trials · {payload['images']} images"
                ),
                completed=done_now,
                total=total_sections,
                data=payload,
            ),
        )

    if options.enrich and options.images:
        _clean_stale_images(report_dir / "images")

    enrichment = Enrichment()

    async with HTTPClient(
        cache=cache,
        use_cache=options.use_cache,
        transport=http_transport,
    ) as http:
        pubmed = PubMedClient(
            http,
            api_key=cfg.ncbi_api_key,
            email=cfg.ncbi_email,
        )
        trials_client = ClinicalTrialsClient(http)
        openfda = OpenFDAClient(http)
        openalex = OpenAlexClient(http)
        pubchem = PubChemClient(http)
        europepmc = EuropePMCClient(http)

        def _section_retmax(spec: SectionSpec) -> int:
            base = min(options.max_sources, spec.retmax)
            return min(base * 2, 20) if options.depth == "deep" else base

        if mode == Mode.research:
            fda_task = openfda.fetch_label(clean_topic)
            pubchem_task = pubchem.fetch_compound(clean_topic)
            fda_res, pubchem_res = await asyncio.gather(
                fda_task, pubchem_task, return_exceptions=True
            )
            if isinstance(fda_res, FDALabel):
                fda_label = fda_res
            if isinstance(pubchem_res, PubChemCompound):
                compound = pubchem_res
            await _emit(
                on_event,
                ProgressEvent(
                    type="context_fetched",
                    message=(
                        f"Reference context: openFDA={'found' if fda_label else 'none'}, "
                        f"PubChem={'found' if compound else 'none'}"
                    ),
                    completed=0,
                    total=total_sections,
                ),
            )

        await _emit(
            on_event,
            ProgressEvent(
                type="stage",
                message="Retrieving literature & synthesizing sections",
                completed=0,
                total=total_sections,
                data={
                    "stage": "sections",
                    "label": "Retrieving literature & synthesizing sections",
                },
            ),
        )
        if options.enrich:
            await _emit(
                on_event,
                ProgressEvent(
                    type="stage",
                    message="Enriching with visuals, targets & trends",
                    completed=0,
                    total=total_sections,
                    data={
                        "stage": "enrichment",
                        "label": "Enriching with visuals, targets & trends",
                    },
                ),
            )

        semaphore = asyncio.Semaphore(cfg.concurrency)

        async def _on_enrich_step(enr: Enrichment) -> None:
            nonlocal running_trials, running_images
            async with progress_lock:
                seen_source_ids.update(enr.extra_sources.keys())
                if enr.trials_summary and enr.trials_summary.total is not None:
                    running_trials = max(running_trials, enr.trials_summary.total)
                running_images = max(running_images, len(enr.images))
            await _emit_counter()

        async def _run_section(spec: SectionSpec) -> tuple[Section, list[Source], list[Trial]]:
            nonlocal completed_count, running_findings, running_trials
            async with semaphore:
                await _emit(
                    on_event,
                    ProgressEvent(
                        type="section_started",
                        section_key=spec.key,
                        section_title=spec.title,
                        message=f"Fetching sources for {spec.title}",
                        completed=completed_count,
                        total=total_sections,
                    ),
                )
                try:
                    if spec.source_strategy == "trials":
                        retmax = _section_retmax(spec)
                        trials = await trials_client.search(
                            clean_topic,
                            mode=mode,
                            page_size=retmax,
                        )
                        trial_sources = [trial_to_source(t) for t in trials]
                        await _emit(
                            on_event,
                            ProgressEvent(
                                type="sources_fetched",
                                section_key=spec.key,
                                section_title=spec.title,
                                sources_count=len(trials),
                                message=f"Retrieved {len(trials)} clinical trial(s)",
                                completed=completed_count,
                                total=total_sections,
                                data={"titles": [t.title for t in trials[:3]]},
                            ),
                        )
                        for t in trials[:2]:
                            await _emit(
                                on_event,
                                ProgressEvent(
                                    type="discovery",
                                    message=f"{t.title} — {t.status}",
                                    completed=completed_count,
                                    total=total_sections,
                                    data={
                                        "kind": "trial",
                                        "title": t.title,
                                        "detail": t.status,
                                        "url": t.url,
                                    },
                                ),
                            )
                        findings = [
                            Finding(
                                title=f"{t.nct_id}: {t.title}",
                                summary=t.summary
                                or "No brief summary provided on ClinicalTrials.gov.",
                                details=[
                                    f"Status: {t.status}",
                                    *([f"Phases: {', '.join(t.phases)}"] if t.phases else []),
                                    *(
                                        [f"Interventions: {', '.join(t.interventions[:5])}"]
                                        if t.interventions
                                        else []
                                    ),
                                ],
                                evidence_level=EvidenceLevel.emerging,
                                source_ids=[t.nct_id],
                                unverified=False,
                            )
                            for t in trials
                        ]
                        sec = Section(
                            key=spec.key,
                            title=spec.title,
                            description=spec.description,
                            summary=(
                                f"Retrieved {len(trials)} registered clinical study record(s) from ClinicalTrials.gov."
                                if trials
                                else "No registered clinical trials found for this query on ClinicalTrials.gov."
                            ),
                            findings=findings,
                            source_ids=[t.nct_id for t in trials],
                            status="ok",
                        )
                        async with progress_lock:
                            completed_count += 1
                            done_now = completed_count
                            seen_source_ids.update(s.id for s in trial_sources)
                            running_findings += len(sec.findings)
                            running_trials = max(running_trials, len(trials))
                        await _emit(
                            on_event,
                            ProgressEvent(
                                type="section_done",
                                section_key=spec.key,
                                section_title=spec.title,
                                status=sec.status,
                                sources_count=len(trial_sources),
                                message=f"Completed {spec.title}",
                                completed=done_now,
                                total=total_sections,
                                data={
                                    "findings": len(sec.findings),
                                    "top_findings": [f.title for f in sec.findings[:2]],
                                },
                            ),
                        )
                        if sec.findings:
                            await _emit(
                                on_event,
                                ProgressEvent(
                                    type="discovery",
                                    message=f"{sec.findings[0].title} — {spec.title}",
                                    completed=done_now,
                                    total=total_sections,
                                    data={
                                        "kind": "finding",
                                        "title": sec.findings[0].title,
                                        "detail": spec.title,
                                        "url": None,
                                    },
                                ),
                            )
                        await _emit_counter()
                        return sec, trial_sources, trials

                    section_sources: list[Source] = []
                    if spec.source_strategy == "europepmc":
                        retmax = _section_retmax(spec)
                        clean_epmc = clean_topic.replace('"', "").strip()
                        if spec.key == "preprints":
                            epmc_sources = await europepmc.search(
                                f'TITLE_ABS:"{clean_epmc}"',
                                limit=retmax,
                                preprints_only=True,
                            )
                        else:
                            epmc_sources = await europepmc.search(
                                (
                                    f'(TITLE:"{clean_epmc}") AND '
                                    '(PUB_TYPE:"review" OR PUB_TYPE:"research-article" OR '
                                    'PUB_TYPE:"clinical trial" OR PUB_TYPE:"meta-analysis") '
                                    "AND SRC:MED"
                                ),
                                limit=retmax,
                                sort="CITED desc",
                            )
                        section_sources.extend(epmc_sources)
                    else:
                        if spec.use_pubchem and compound is not None:
                            section_sources.append(compound.to_source())
                        if spec.fda_fields and fda_label is not None:
                            fda_src = fda_label.source_for_fields(spec.fda_fields, suffix=spec.key)
                            if fda_src is not None:
                                section_sources.append(fda_src)

                        query = spec.build_pubmed_query(clean_topic)
                        if query:
                            retmax = _section_retmax(spec)
                            pm_sources = await pubmed.search(query, retmax=retmax)
                            section_sources.extend(pm_sources)

                    # Deduplicate while preserving order
                    deduped_sources: list[Source] = []
                    seen_ids: set[str] = set()
                    for src in section_sources:
                        if src.id not in seen_ids:
                            deduped_sources.append(src)
                            seen_ids.add(src.id)

                    await _emit(
                        on_event,
                        ProgressEvent(
                            type="sources_fetched",
                            section_key=spec.key,
                            section_title=spec.title,
                            sources_count=len(deduped_sources),
                            message=f"Retrieved {len(deduped_sources)} source(s) for {spec.title}",
                            completed=completed_count,
                            total=total_sections,
                            data={"titles": [s.title for s in deduped_sources[:3]]},
                        ),
                    )

                    # Emit discovery events for most-cited paper (if any) and up to 2 papers
                    cited_sources = [s for s in deduped_sources if s.cited_by]
                    most_cited_id: str | None = None
                    if cited_sources:
                        top_cited = max(cited_sources, key=lambda s: s.cited_by or 0)
                        most_cited_id = top_cited.id
                        await _emit(
                            on_event,
                            ProgressEvent(
                                type="discovery",
                                message=f"{top_cited.title} — cited {top_cited.cited_by:,} times",
                                completed=completed_count,
                                total=total_sections,
                                data={
                                    "kind": "paper",
                                    "title": top_cited.title,
                                    "detail": f"cited {top_cited.cited_by:,} times",
                                    "url": top_cited.url,
                                },
                            ),
                        )

                    emitted_papers = 0
                    for src in deduped_sources:
                        if emitted_papers >= 2:
                            break
                        if src.id == most_cited_id:
                            continue
                        if src.kind not in {"pubmed", "europepmc"}:
                            continue
                        detail = _paper_detail(src)
                        await _emit(
                            on_event,
                            ProgressEvent(
                                type="discovery",
                                message=f"{src.title}" + (f" — {detail}" if detail else ""),
                                completed=completed_count,
                                total=total_sections,
                                data={
                                    "kind": "paper",
                                    "title": src.title,
                                    "detail": detail,
                                    "url": src.url,
                                },
                            ),
                        )
                        emitted_papers += 1

                    if provider is None:
                        sec = build_evidence_only_section(spec, deduped_sources)
                    elif not deduped_sources:
                        sec = Section(
                            key=spec.key,
                            title=spec.title,
                            description=spec.description,
                            summary="No supporting sources were retrieved for this section.",
                            findings=[],
                            source_ids=[],
                            status="ok",
                        )
                        if spec.key == "preprints":
                            _enforce_preprints_guardrails(sec)
                    else:
                        user_prompt = build_user_prompt(
                            topic=clean_topic,
                            mode=mode,
                            spec=spec,
                            sources=deduped_sources,
                            enabled_categories=options.categories if spec.categories else None,
                        )
                        try:
                            draft = await provider.generate(
                                system=SYSTEM_PROMPT,
                                user=user_prompt,
                                schema=SectionDraft,
                            )
                            validated_findings = validate_citations(
                                draft.findings,
                                {s.id for s in deduped_sources},
                            )
                            sec = Section(
                                key=spec.key,
                                title=spec.title,
                                description=spec.description,
                                summary=draft.summary.strip(),
                                findings=validated_findings,
                                source_ids=[s.id for s in deduped_sources],
                                status="ok",
                            )
                            if spec.key == "preprints":
                                _enforce_preprints_guardrails(sec)
                        except Refusal as exc:
                            sec = Section(
                                key=spec.key,
                                title=spec.title,
                                description=spec.description,
                                summary="Synthesis was declined by the language model; raw retrieved sources remain listed in References.",
                                findings=[],
                                source_ids=[s.id for s in deduped_sources],
                                status="refused",
                                error=str(exc),
                            )

                    async with progress_lock:
                        completed_count += 1
                        done_now = completed_count
                        seen_source_ids.update(s.id for s in deduped_sources)
                        running_findings += len(sec.findings)
                    await _emit(
                        on_event,
                        ProgressEvent(
                            type="section_done",
                            section_key=spec.key,
                            section_title=spec.title,
                            status=sec.status,
                            sources_count=len(deduped_sources),
                            message=f"Completed {spec.title} ({sec.status})",
                            completed=done_now,
                            total=total_sections,
                            data={
                                "findings": len(sec.findings),
                                "top_findings": [f.title for f in sec.findings[:2]],
                            },
                        ),
                    )
                    if sec.findings:
                        await _emit(
                            on_event,
                            ProgressEvent(
                                type="discovery",
                                message=f"{sec.findings[0].title} — {spec.title}",
                                completed=done_now,
                                total=total_sections,
                                data={
                                    "kind": "finding",
                                    "title": sec.findings[0].title,
                                    "detail": spec.title,
                                    "url": None,
                                },
                            ),
                        )
                    await _emit_counter()
                    return sec, deduped_sources, []

                except Exception as exc:
                    sec = Section(
                        key=spec.key,
                        title=spec.title,
                        description=spec.description,
                        summary="",
                        findings=[],
                        source_ids=[],
                        status="error",
                        error=str(exc),
                    )
                    async with progress_lock:
                        completed_count += 1
                        done_now = completed_count
                    await _emit(
                        on_event,
                        ProgressEvent(
                            type="section_failed",
                            section_key=spec.key,
                            section_title=spec.title,
                            status="error",
                            message=f"Section {spec.title} failed: {exc}",
                            completed=done_now,
                            total=total_sections,
                        ),
                    )
                    await _emit_counter()
                    return sec, [], []

        sections_coro = asyncio.gather(*(_run_section(spec) for spec in specs))
        if options.enrich:
            enrich_coro = gather_enrichment(
                clean_topic,
                mode,
                options,
                http=http,
                settings=cfg,
                report_dir=report_dir,
                emit=on_event,
                compound_cid=compound.cid if compound is not None else None,
                compound_name=compound.name if compound is not None else None,
                on_step_done=_on_enrich_step,
            )
            results, enrichment = await asyncio.gather(sections_coro, enrich_coro)
        else:
            results = await sections_coro

        sections: list[Section] = []
        for sec, sec_sources, sec_trials in results:
            sections.append(sec)
            for src in sec_sources:
                all_sources.setdefault(src.id, src)
            collected_trials.extend(sec_trials)

        for sid, src in enrichment.extra_sources.items():
            all_sources.setdefault(sid, src)

        # Fill missing PubMed citation counts via OpenAlex (single batched call; failure = skip)
        pmids_missing = [
            src.id for src in all_sources.values() if src.kind == "pubmed" and src.cited_by is None
        ]
        if pmids_missing:
            try:
                counts = await openalex.citation_counts(pmids_missing)
                for src in all_sources.values():
                    if src.kind == "pubmed" and src.cited_by is None:
                        bare = src.id[5:].strip() if src.id.upper().startswith("PMID:") else src.id
                        if bare in counts:
                            src.cited_by = counts[bare]
            except Exception:
                pass

    for src in all_sources.values():
        if not src.study_type:
            src.study_type = (
                "preprint"
                if src.is_preprint
                else classify_study_type(src.publication_types, is_preprint=src.is_preprint)
            )

    overview_text = ""
    for sec in sections:
        if sec.key == "overview" and sec.summary:
            overview_text = sec.summary
            break
    if not overview_text:
        overview_text = (
            f"Evidence-grounded {mode.value} report on {clean_topic} compiled from "
            f"{len(all_sources)} unique public biomedical source(s) and "
            f"{len(collected_trials)} registered clinical trial(s)."
        )

    report = Report(
        topic=clean_topic,
        mode=mode,
        generated_at=datetime.now(UTC),
        provider=provider.name if provider else "none",
        model=provider.model if provider else None,
        overview=overview_text,
        sections=sections,
        sources=all_sources,
        trials=collected_trials,
        compound=compound.to_dict() if compound else None,
        images=enrichment.images,
        gene_associations=enrichment.gene_associations,
        known_drugs=enrichment.known_drugs,
        adverse_events=enrichment.adverse_events,
        approvals=enrichment.approvals,
        pipeline_trials=enrichment.pipeline_trials,
        funded_projects=enrichment.funded_projects,
        funding_by_year=enrichment.funding_by_year,
        patient_resources=enrichment.patient_resources,
        disclaimer=DISCLAIMER,
    )

    if provider is not None:
        await _emit(
            on_event,
            ProgressEvent(
                type="stage",
                message="Synthesizing executive insights",
                completed=total_sections,
                total=total_sections,
                data={"stage": "insights", "label": "Synthesizing executive insights"},
            ),
        )
        # Insights and image placement are independent AI calls: run them together.
        insights, _ = await asyncio.gather(
            build_insights(report, provider),
            assign_image_placements(report, provider) if report.images else asyncio.sleep(0),
        )
        report.insights = insights
    else:
        report.insights = fallback_insights(report)
        if report.images:
            await assign_image_placements(report, provider)

    await _emit(
        on_event,
        ProgressEvent(
            type="stage",
            message="Building charts & finalizing report",
            completed=total_sections,
            total=total_sections,
            data={"stage": "finalizing", "label": "Building charts & finalizing report"},
        ),
    )
    report.charts = build_charts(
        report,
        publications_by_year=enrichment.publications_by_year or None,
        trials_summary=enrichment.trials_summary,
    )
    report.key_numbers = build_key_numbers(
        report,
        publications_total=enrichment.publications_total_5y,
        trials_summary=enrichment.trials_summary,
        faers_total=enrichment.faers_total,
    )

    elapsed = round(time.monotonic() - start_time, 2)
    report.stats = ReportStats(
        sections_total=len(sections),
        sections_ok=sum(1 for s in sections if s.status == "ok"),
        sections_evidence_only=sum(1 for s in sections if s.status == "evidence_only"),
        sections_error=sum(1 for s in sections if s.status == "error"),
        sections_refused=sum(1 for s in sections if s.status == "refused"),
        sources_count=len(all_sources),
        findings_count=sum(len(s.findings) for s in sections),
        unverified_findings_count=sum(1 for s in sections for f in s.findings if f.unverified),
        trials_count=len(collected_trials),
        elapsed_seconds=elapsed,
    )

    _clean_report_prose(report)

    if save:
        _save_report_json(report, cfg.data_dir)

    await _emit(
        on_event,
        ProgressEvent(
            type="report_done",
            message=f"Finished report for '{clean_topic}' in {elapsed:.1f}s",
            completed=total_sections,
            total=total_sections,
            data={"mode": mode.value, "slug": slug},
        ),
    )
    return report
