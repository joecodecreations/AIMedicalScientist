"""Concurrent enrichment (visuals, Open Targets, FAERS, Drugs@FDA, NIH RePORTER, MedlinePlus, PubMed trends, Trials summary/pipeline) & image placement."""

from __future__ import annotations

import asyncio
import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from aims.config import ReportOptions, Settings
from aims.llm.base import LLMProvider
from aims.models import (
    AdverseEventCount,
    DrugApproval,
    FundedProject,
    GeneAssociation,
    KnownDrug,
    Mode,
    PatientResource,
    PipelineTrial,
    Report,
    ReportImage,
    Source,
)
from aims.sources.base import HTTPClient, truncate_text
from aims.sources.clinicaltrials import ClinicalTrialsClient, TrialsSummary
from aims.sources.drugsfda import DrugsFDAClient
from aims.sources.drugsfda import to_source as approval_to_source
from aims.sources.faers import FAERSClient
from aims.sources.medlineplus import MedlinePlusClient
from aims.sources.medlineplus import to_source as patient_resource_to_source
from aims.sources.nih_reporter import NIHReporterClient
from aims.sources.nih_reporter import to_source as funded_project_to_source
from aims.sources.opentargets import OpenTargetsClient
from aims.sources.pubchem import structure_image
from aims.sources.pubmed import PubMedClient
from aims.sources.wikipedia import WikipediaClient, WikiSummary

logger = logging.getLogger(__name__)

MAX_IMAGES = 8
MAX_INLINE_PER_SECTION = 2

ENRICHMENT_SOURCE_NAMES: tuple[str, ...] = (
    "Wikipedia",
    "Open Targets",
    "FAERS",
    "PubMed",
    "ClinicalTrials.gov",
    "Drugs@FDA",
    "NIH RePORTER",
    "MedlinePlus",
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]{4,}")
_STOPWORDS = frozenset(
    {
        "this",
        "that",
        "with",
        "from",
        "into",
        "about",
        "showing",
        "image",
        "figure",
        "file",
        "view",
        "human",
        "clinical",
        "study",
        "studies",
        "evidence",
        "disease",
        "patient",
        "patients",
    }
)

_KEYWORD_SECTION_RULES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        re.compile(
            r"\b(nerve|anatomy|diagram|histolog\w*|patholog\w*|microscop\w*|staging|radiograph|ct|mri|scan|x-ray|organ|tissue|cell)\b",
            re.IGNORECASE,
        ),
        ("overview",),
    ),
    (
        re.compile(
            r"\b(formula|structure|molecule|molecular|chemical|drug|compound|receptor|pathway|binding|mechanism|inhibitor|tablet|pill)\b",
            re.IGNORECASE,
        ),
        ("mechanism_of_action", "curative_treatments", "symptomatic_treatments"),
    ),
    (
        re.compile(r"\b(symptom|rash|lesion|sign|presentation)\b", re.IGNORECASE),
        ("symptoms",),
    ),
    (
        re.compile(
            r"\b(gene|genetic|dna|chromosome|mutation|genome|biomarker|protein)\b",
            re.IGNORECASE,
        ),
        ("known_genetic_markers",),
    ),
    (
        re.compile(r"\b(adverse|side effect|toxicity|warning|overdose)\b", re.IGNORECASE),
        ("adverse_effects", "toxicity"),
    ),
)

_IMAGE_PLACEMENT_SYSTEM_PROMPT = """You are assisting with visual layout for a biomedical research report.
Given a list of licensed images (each with an image_id, role, title, and caption) and a list of report sections (each with a section_key and title), assign each non-hero image to the single section it best illustrates, or null if it does not clearly fit any section.

Rules:
1. Only use exact section_key values from the provided section list, or null. For hero images, always return section_key: null.
2. Assign at most 2 images to the same section.
3. Return one entry per image_id (including hero and gallery images).
4. For every image (hero, inline, or gallery), set caption_en to a faithful, short English rewrite or translation of the provided title and caption whenever the caption is non-English or needs tidying. Translate or tidy only what is given and add nothing that is not in it; return null when the caption is already good English."""


class ImagePlacementItem(BaseModel):
    """Single image-to-section placement decision."""

    image_id: str
    section_key: str | None = None
    caption_en: str | None = None


class ImagePlacements(BaseModel):
    """Structured LLM output mapping non-hero images to report sections."""

    placements: list[ImagePlacementItem] = Field(default_factory=list)


@dataclass
class Enrichment:
    """Aggregated enrichment artifacts collected concurrently with report sections."""

    images: list[ReportImage] = field(default_factory=list)
    gene_associations: list[GeneAssociation] = field(default_factory=list)
    known_drugs: list[KnownDrug] = field(default_factory=list)
    adverse_events: list[AdverseEventCount] = field(default_factory=list)
    faers_total: int | None = None
    publications_by_year: dict[int, int] = field(default_factory=dict)
    publications_total_5y: int | None = None
    trials_summary: TrialsSummary | None = None
    wiki_summary: WikiSummary | None = None
    approvals: list[DrugApproval] = field(default_factory=list)
    pipeline_trials: list[PipelineTrial] = field(default_factory=list)
    funded_projects: list[FundedProject] = field(default_factory=list)
    funding_by_year: dict[int, int] = field(default_factory=dict)
    patient_resources: list[PatientResource] = field(default_factory=list)
    extra_sources: dict[str, Source] = field(default_factory=dict)


def _pipeline_trial_to_source(trial: PipelineTrial) -> Source:
    """Convert a PipelineTrial into a citable Source record."""
    parts: list[str] = []
    if trial.phase:
        parts.append(f"Phase: {trial.phase}")
    if trial.status:
        parts.append(f"Status: {trial.status}")
    if trial.interventions:
        parts.append(f"Interventions: {', '.join(trial.interventions[:5])}")
    if trial.sponsor:
        parts.append(f"Sponsor: {trial.sponsor}")
    if trial.completion_date:
        parts.append(f"Primary completion: {trial.completion_date}")
    year: int | None = None
    if len(trial.start_date) >= 4 and trial.start_date[:4].isdigit():
        year = int(trial.start_date[:4])
    return Source(
        id=trial.nct_id,
        kind="clinicaltrials",
        title=trial.title,
        url=trial.url or f"https://clinicaltrials.gov/study/{trial.nct_id}",
        year=year,
        snippet=truncate_text(" | ".join(parts), max_chars=1500),
        publication_types=["Clinical Trial Registry"],
    )


def _first_sentence(text: str) -> str:
    clean = " ".join(text.split())
    if not clean:
        return ""
    parts = _SENTENCE_SPLIT_RE.split(clean, maxsplit=1)
    first = parts[0].strip()
    return first[:280].rstrip() + ("…" if len(first) > 280 else "")


async def _call_emit(emit: Callable[..., Any] | None, event: Any) -> None:
    if emit is None:
        return
    result = emit(event)
    if inspect.isawaitable(result):
        await result


async def _emit_discovery(
    emit: Callable[..., Any] | None,
    *,
    kind: str,
    title: str,
    detail: str = "",
    url: str | None = None,
) -> None:
    if emit is None:
        return
    from aims.pipeline import ProgressEvent

    await _call_emit(
        emit,
        ProgressEvent(
            type="discovery",
            message=f"{title}" + (f" — {detail}" if detail else ""),
            data={
                "kind": kind,
                "title": title,
                "detail": detail,
                "url": url,
            },
        ),
    )


async def _emit_counter(
    emit: Callable[..., Any] | None,
    enrichment: Enrichment,
    on_step_done: Callable[[Enrichment], Awaitable[None]] | None,
) -> None:
    if on_step_done is not None:
        await on_step_done(enrichment)
        return
    if emit is None:
        return
    from aims.pipeline import ProgressEvent

    trials_count = (
        enrichment.trials_summary.total
        if enrichment.trials_summary and enrichment.trials_summary.total is not None
        else 0
    )
    await _call_emit(
        emit,
        ProgressEvent(
            type="counter",
            message="Enrichment progress updated",
            data={
                "sources": len(enrichment.extra_sources),
                "findings": 0,
                "trials": trials_count,
                "images": len(enrichment.images),
            },
        ),
    )


async def gather_enrichment(
    topic: str,
    mode: Mode,
    options: ReportOptions,
    *,
    http: HTTPClient,
    settings: Settings,
    report_dir: Path,
    emit: Callable[..., Any] | None = None,
    compound_cid: int | None = None,
    compound_name: str | None = None,
    on_step_done: Callable[[Enrichment], Awaitable[None]] | None = None,
) -> Enrichment:
    """Gather optional enrichment data concurrently. Individual step failures are logged and skipped."""
    clean_topic = topic.strip()
    enrichment = Enrichment()
    if not clean_topic:
        return enrichment

    wiki = WikipediaClient(http)
    ot = OpenTargetsClient(http)
    faers = FAERSClient(http)
    pubmed = PubMedClient(http, api_key=settings.ncbi_api_key, email=settings.ncbi_email)
    trials_client = ClinicalTrialsClient(http)
    drugsfda = DrugsFDAClient(http)
    nih = NIHReporterClient(http)
    medlineplus = MedlinePlusClient(http)

    depth_mult = 2 if getattr(options, "depth", "standard") == "deep" else 1
    pipeline_limit = 25 * depth_mult
    funding_limit = 10 * depth_mult
    ot_done = asyncio.Event()

    async def _step_wikipedia() -> None:
        try:
            summary = await wiki.fetch_summary(clean_topic)
            if summary is not None:
                enrichment.wiki_summary = summary
                first = _first_sentence(summary.extract)
                if first:
                    await _emit_discovery(
                        emit,
                        kind="summary",
                        title=summary.title,
                        detail=first,
                        url=summary.page_url,
                    )

            if options.images:
                candidates = await wiki.fetch_images(clean_topic, limit=MAX_IMAGES)
                if mode == Mode.research and compound_cid is not None:
                    pubchem_img = structure_image(compound_cid, compound_name or clean_topic)
                    has_hero = any(img.role == "hero" for img in candidates)
                    if has_hero:
                        pubchem_img = pubchem_img.model_copy(update={"role": "gallery"})
                        candidates = (candidates + [pubchem_img])[:MAX_IMAGES]
                    else:
                        candidates = ([pubchem_img] + candidates)[:MAX_IMAGES]

                if candidates:
                    images_dir = report_dir / "images"
                    downloaded_list = await asyncio.gather(
                        *(wiki.download_image(img, images_dir) for img in candidates),
                        return_exceptions=True,
                    )
                    kept: list[ReportImage] = []
                    for item in downloaded_list:
                        if isinstance(item, ReportImage) and item.filename:
                            kept.append(item)
                    enrichment.images = kept[:MAX_IMAGES]
                    for img in enrichment.images:
                        await _emit_discovery(
                            emit,
                            kind="image",
                            title=img.title,
                            detail=img.license,
                            url=img.source_url,
                        )
        except Exception:
            logger.debug("Wikipedia/image enrichment failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_opentargets() -> None:
        try:
            if mode == Mode.medical:
                entity = await ot.search_entity(clean_topic, "disease")
                if entity is not None:
                    efo_id, name = entity
                    targets, drugs = await asyncio.gather(
                        ot.disease_targets(efo_id, limit=15),
                        ot.disease_drugs(efo_id, limit=25),
                    )
                    enrichment.gene_associations = targets
                    enrichment.known_drugs = drugs
                    if targets or drugs:
                        src = ot.to_source(
                            efo_id,
                            name,
                            entity_type="disease",
                            targets=targets,
                            drugs=drugs,
                        )
                        enrichment.extra_sources[src.id] = src
                    for gene in targets[:3]:
                        await _emit_discovery(
                            emit,
                            kind="gene",
                            title=gene.symbol,
                            detail=f"association score {gene.score:.2f}",
                            url=gene.url or None,
                        )
            else:
                entity = await ot.search_entity(clean_topic, "drug")
                if entity is not None:
                    chembl_id, name = entity
                    profile = await ot.drug_profile(chembl_id)
                    drugs = profile.get("known_drugs") or []
                    mechanisms = profile.get("mechanisms") or []
                    enrichment.known_drugs = drugs
                    if drugs or mechanisms:
                        src = ot.to_source(
                            chembl_id,
                            name,
                            entity_type="drug",
                            drugs=drugs,
                            mechanisms=mechanisms,
                        )
                        enrichment.extra_sources[src.id] = src
        except Exception:
            logger.debug("Open Targets enrichment failed for %r", clean_topic, exc_info=True)
        finally:
            ot_done.set()
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_faers() -> None:
        if mode != Mode.research:
            return
        try:
            reactions, total = await asyncio.gather(
                faers.top_reactions(clean_topic, limit=15),
                faers.total_reports(clean_topic),
            )
            enrichment.adverse_events = reactions
            enrichment.faers_total = total
            if total is not None:
                await _emit_discovery(
                    emit,
                    kind="number",
                    title=f"{total:,} FDA FAERS reports",
                    detail="Spontaneous adverse event reports",
                    url=None,
                )
        except Exception:
            logger.debug("FAERS enrichment failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_pubmed_counts() -> None:
        try:
            current_year = datetime.now(UTC).year
            start_year = current_year - 14
            query_topic = clean_topic.replace('"', "").strip()
            counts = await pubmed.count_by_year(
                f'"{query_topic}"[Title/Abstract]',
                start_year,
                current_year,
            )
            enrichment.publications_by_year = counts
            full_5y = [counts[y] for y in range(current_year - 5, current_year) if y in counts]
            if full_5y:
                enrichment.publications_total_5y = sum(full_5y)
        except Exception:
            logger.debug("PubMed count_by_year failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_trials_summary() -> None:
        try:
            summary = await trials_client.summarize(clean_topic, mode=mode)
            enrichment.trials_summary = summary
            if summary.total is not None:
                await _emit_discovery(
                    emit,
                    kind="number",
                    title=f"{summary.total:,} registered clinical trials",
                    detail="ClinicalTrials.gov",
                    url=None,
                )
        except Exception:
            logger.debug("ClinicalTrials summarize failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_pipeline_trials() -> None:
        try:
            trials = await trials_client.pipeline(clean_topic, limit=pipeline_limit)
            enrichment.pipeline_trials = trials
            for trial in trials:
                src = _pipeline_trial_to_source(trial)
                enrichment.extra_sources.setdefault(src.id, src)
            for trial in trials[:3]:
                detail_parts = [p for p in (trial.phase, trial.status) if p]
                await _emit_discovery(
                    emit,
                    kind="trial",
                    title=trial.title,
                    detail=" · ".join(detail_parts) or "ClinicalTrials.gov",
                    url=trial.url or None,
                )
        except Exception:
            logger.debug("ClinicalTrials pipeline failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_drugsfda() -> None:
        try:
            if mode == Mode.research:
                names = [n for n in (compound_name, clean_topic) if n]
            else:
                await ot_done.wait()
                names = [
                    d.name
                    for d in enrichment.known_drugs
                    if d.name and d.max_phase is not None and d.max_phase >= 4
                ][:12]
            if not names:
                return
            approvals = await drugsfda.approvals_for(names, max_names=12)
            enrichment.approvals = approvals
            for approval in approvals:
                src = approval_to_source(approval)
                enrichment.extra_sources.setdefault(src.id, src)
            for approval in approvals[:3]:
                label = approval.brand_name or approval.generic_name or approval.application_number
                detail = (
                    f"Drugs@FDA · approved {approval.approval_date}"
                    if approval.approval_date
                    else f"Drugs@FDA · {approval.application_number}"
                )
                await _emit_discovery(
                    emit,
                    kind="drug",
                    title=label,
                    detail=detail,
                    url=approval.url or None,
                )
        except Exception:
            logger.debug("Drugs@FDA enrichment failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_nih_reporter() -> None:
        try:
            projects_res, funding_res = await asyncio.gather(
                nih.search(clean_topic, limit=funding_limit),
                nih.funding_by_year(clean_topic),
                return_exceptions=True,
            )
            if isinstance(projects_res, list):
                enrichment.funded_projects = projects_res
                for proj in projects_res:
                    src = funded_project_to_source(proj)
                    enrichment.extra_sources.setdefault(src.id, src)
                for proj in projects_res[:3]:
                    detail_parts = ["NIH RePORTER"]
                    if proj.institute:
                        detail_parts.append(proj.institute)
                    if proj.award_amount is not None:
                        detail_parts.append(f"${proj.award_amount:,}")
                    await _emit_discovery(
                        emit,
                        kind="number",
                        title=proj.title,
                        detail=" · ".join(detail_parts),
                        url=proj.url or None,
                    )
            if isinstance(funding_res, dict):
                enrichment.funding_by_year = funding_res
        except Exception:
            logger.debug("NIH RePORTER enrichment failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    async def _step_medlineplus() -> None:
        try:
            resources = await medlineplus.search(clean_topic, limit=3)
            # Keep the top hit, and later hits only when they are clearly about the topic.
            needle = clean_topic.casefold()
            resources = [
                res
                for idx, res in enumerate(resources)
                if idx == 0 or needle in res.title.casefold()
            ]
            enrichment.patient_resources = resources
            for res in resources:
                src = patient_resource_to_source(res)
                enrichment.extra_sources.setdefault(src.id, src)
            for res in resources[:3]:
                await _emit_discovery(
                    emit,
                    kind="summary",
                    title=res.title,
                    detail="MedlinePlus",
                    url=res.url or None,
                )
        except Exception:
            logger.debug("MedlinePlus enrichment failed for %r", clean_topic, exc_info=True)
        finally:
            await _emit_counter(emit, enrichment, on_step_done)

    await asyncio.gather(
        _step_wikipedia(),
        _step_opentargets(),
        _step_faers(),
        _step_pubmed_counts(),
        _step_trials_summary(),
        _step_pipeline_trials(),
        _step_drugsfda(),
        _step_nih_reporter(),
        _step_medlineplus(),
    )
    return enrichment


def _tokens(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(text.lower()) if tok not in _STOPWORDS}


def _heuristic_place_images(report: Report) -> None:
    """Assign non-hero images to sections using keyword rules + token overlap (max 2 per section)."""
    valid_keys = {s.key for s in report.sections}
    if not valid_keys:
        return

    section_tokens: dict[str, set[str]] = {}
    for sec in report.sections:
        sec_text = " ".join([sec.title, *(f.title for f in sec.findings)])
        section_tokens[sec.key] = _tokens(sec_text)

    counts: dict[str, int] = {}
    for img in report.images:
        if img.role == "hero":
            continue
        img_text = f"{img.title} {img.caption}".strip()
        chosen: str | None = None

        # 1. Domain keyword rules
        for pattern, target_keys in _KEYWORD_SECTION_RULES:
            if pattern.search(img_text):
                for key in target_keys:
                    if key in valid_keys and counts.get(key, 0) < MAX_INLINE_PER_SECTION:
                        chosen = key
                        break
                if chosen:
                    break

        # 2. Token overlap with section title + finding titles
        if chosen is None:
            img_toks = _tokens(img_text)
            if img_toks:
                best_key: str | None = None
                best_overlap = 0
                for sec in report.sections:
                    if counts.get(sec.key, 0) >= MAX_INLINE_PER_SECTION:
                        continue
                    overlap = len(img_toks & section_tokens[sec.key])
                    if overlap > best_overlap:
                        best_overlap = overlap
                        best_key = sec.key
                if best_key is not None and best_overlap >= 1:
                    chosen = best_key

        if chosen is not None:
            img.role = "inline"
            img.section_key = chosen
            counts[chosen] = counts.get(chosen, 0) + 1
        else:
            img.role = "gallery"
            img.section_key = None


async def assign_image_placements(report: Report, provider: LLMProvider | None) -> None:
    """Place non-hero images inline in relevant sections via LLM or keyword heuristic fallback."""
    if not report.images:
        return
    non_hero = [img for img in report.images if img.role != "hero"]
    if not non_hero and provider is None:
        return
    if not report.sections and provider is None:
        return

    valid_keys = {s.key for s in report.sections}
    if provider is not None:
        sections_lines = [f"- {s.key}: {s.title}" for s in report.sections]
        images_lines = [
            f"- {img.id} (role={img.role}): title={img.title!r} | caption={img.caption!r}"
            for img in report.images
        ]
        user_prompt = (
            f"Topic: {report.topic}\n\n"
            "Sections:\n" + ("\n".join(sections_lines) if sections_lines else "(none)") + "\n\n"
            "Images:\n" + "\n".join(images_lines)
        )
        try:
            result = await provider.generate(
                system=_IMAGE_PLACEMENT_SYSTEM_PROMPT,
                user=user_prompt,
                schema=ImagePlacements,
            )
            by_id = {img.id: img for img in report.images}
            counts: dict[str, int] = {}
            for item in result.placements:
                img = by_id.get(item.image_id)
                if img is None:
                    continue
                caption_en = (item.caption_en or "").strip()
                if caption_en:
                    img.caption = caption_en
                if img.role == "hero":
                    img.section_key = None
                    continue
                sec_key = (item.section_key or "").strip() or None
                if (
                    sec_key
                    and sec_key in valid_keys
                    and counts.get(sec_key, 0) < MAX_INLINE_PER_SECTION
                ):
                    img.role = "inline"
                    img.section_key = sec_key
                    counts[sec_key] = counts.get(sec_key, 0) + 1
                else:
                    img.role = "gallery"
                    img.section_key = None
            return
        except Exception:
            logger.debug(
                "LLM image placement failed; falling back to keyword heuristic.",
                exc_info=True,
            )

    _heuristic_place_images(report)
