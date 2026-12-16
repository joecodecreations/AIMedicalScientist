"""Report-level executive insights synthesis grounded strictly in report findings."""

from __future__ import annotations

import logging

from aims.llm.base import LLMError, LLMProvider, Refusal
from aims.models import Insight, Insights, InsightsDraft, Report, Source

logger = logging.getLogger(__name__)

MAX_INSIGHTS_PROMPT_CHARS = 60_000

INSIGHTS_SYSTEM_PROMPT = """You are a careful biomedical evidence synthesizer producing a concise, high-signal executive summary of a completed research report.

Rules you MUST follow without exception:
1. Use ONLY the provided report digest and cited source index. Do NOT use outside memory or invent facts, numbers, guidelines, or references.
2. Never use hype or promotional language (e.g., avoid "miracle", "revolutionary", "game-changing", "breakthrough cure"). Never call any therapy or trial a "cure" unless a cited source explicitly uses that term. Stay measured and precise.
3. Never give patient-specific medical advice, personalized dosing, or individual treatment recommendations.
4. Produce:
   - `headline`: one clear, measured sentence capturing the bottom line of the whole report.
   - `items`: 6 to 10 concise items mixing these kinds:
     * "takeaway": the most important established points to know from the report.
     * "breakthrough": major recent advances ONLY if a cited source in the digest supports it, explicitly stating what changed.
     * "on_the_horizon": 1 to 3 items drawn ONLY from late-stage pipeline trials, emerging-therapy findings, or breakthroughs findings in the digest, stating phase/status and noting when evidence is early.
     * "practice_point": what clinical guidelines, meta-analyses, or FDA labels/approvals in the sources state (general information only, never patient-specific advice).
     * "controversy": areas where sources conflict or where clinical evidence is weak/insufficient.
     * "open_question": important gaps or questions that remain unanswered in the sources.
5. Every item MUST cite one or more exact source IDs that appear in the digest (e.g., PMID:12345678, NCT01234567, FDA-APP:NDA021743, FDA:abc:dosage). Do not invent source IDs."""


def _format_source_line(src: Source) -> str:
    meta_parts: list[str] = []
    if src.journal:
        meta_parts.append(src.journal)
    if src.year:
        meta_parts.append(str(src.year))
    suffix = f" ({' '.join(meta_parts)})" if meta_parts else ""
    return f"{src.id} — {src.title}{suffix}"


def _cited_source_ids(report: Report) -> list[str]:
    """Return unique source IDs cited by findings or structured enrichment in report.sources."""
    seen: set[str] = set()
    ordered: list[str] = []
    for section in report.sections:
        for finding in section.findings:
            for sid in finding.source_ids:
                if sid in report.sources and sid not in seen:
                    seen.add(sid)
                    ordered.append(sid)
    for trial in report.pipeline_trials:
        if trial.nct_id in report.sources and trial.nct_id not in seen:
            seen.add(trial.nct_id)
            ordered.append(trial.nct_id)
    for approval in report.approvals:
        sid = f"FDA-APP:{approval.application_number}"
        if sid in report.sources and sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


def _render_enrichment_digest(report: Report) -> str:
    blocks: list[str] = []
    if report.approvals:
        lines = ["## FDA Drug Approvals (Drugs@FDA, US only)"]
        for a in report.approvals[:15]:
            label = a.brand_name or a.generic_name or a.application_number
            meta = [f"FDA-APP:{a.application_number}"]
            if a.generic_name and a.generic_name.lower() != label.lower():
                meta.append(a.generic_name)
            if a.approval_date:
                meta.append(f"approved {a.approval_date}")
            if a.latest_action:
                meta.append(a.latest_action)
            lines.append(f"- {label} ({'; '.join(meta)})")
        blocks.append("\n".join(lines))

    if report.pipeline_trials:
        lines = ["## Late-Stage Clinical Pipeline (ClinicalTrials.gov)"]
        for t in report.pipeline_trials[:20]:
            interventions = ", ".join(t.interventions[:3]) if t.interventions else "N/A"
            comp = f" | Est. completion: {t.completion_date}" if t.completion_date else ""
            lines.append(
                f"- {t.nct_id} [{t.phase} | {t.status}] {t.title} | Interventions: {interventions}{comp}"
            )
        blocks.append("\n".join(lines))

    guideline_sources = [
        s
        for s in report.sources.values()
        if s.study_type in {"guideline", "meta_analysis", "systematic_review"}
    ]
    if guideline_sources:
        lines = ["## Guideline & Meta-Analysis Sources"]
        for s in guideline_sources[:12]:
            yr = f" ({s.year})" if s.year else ""
            lines.append(f"- {s.id} [{s.study_type}] {s.title}{yr}")
        blocks.append("\n".join(lines))

    return "\n\n".join(blocks).strip()


def _render_sections_block(
    report: Report,
    *,
    include_details: bool,
    max_summary_chars: int | None = None,
) -> str:
    lines: list[str] = []
    for section in report.sections:
        if not section.findings:
            continue
        lines.append(f"## {section.title}")
        for finding in section.findings:
            ids_str = ", ".join(finding.source_ids) if finding.source_ids else "none"
            lines.append(
                f"- {finding.title} [evidence: {finding.evidence_level.value}] (sources: {ids_str})"
            )
            summary = finding.summary.strip()
            if max_summary_chars is not None and len(summary) > max_summary_chars:
                summary = summary[: max_summary_chars - 1].rstrip() + "…"
            if summary:
                lines.append(f"  Summary: {summary}")
            if include_details and finding.details:
                for detail in finding.details:
                    clean = detail.strip()
                    if clean:
                        lines.append(f"  Detail: {clean}")
        lines.append("")
    return "\n".join(lines).strip()


def build_insights_digest(
    report: Report,
    *,
    max_chars: int = MAX_INSIGHTS_PROMPT_CHARS,
) -> str:
    """Build a compact report digest capped around `max_chars` by trimming details first."""
    header = (
        f"Topic: {report.topic}\n"
        f"Mode: {report.mode.value}\n\n"
        "Synthesize 6-10 report-level insights from the sections below, citing ONLY source IDs "
        "from the Cited Source Index."
    )

    cited_ids = _cited_source_ids(report)
    source_lines = [_format_source_line(report.sources[sid]) for sid in cited_ids]
    source_block = (
        "Cited Source Index:\n" + "\n".join(source_lines)
        if source_lines
        else "Cited Source Index:\n(none)"
    )

    enrichment_block = _render_enrichment_digest(report)

    def _assemble(sections_text: str, src_text: str) -> str:
        parts = [header, f"Report Findings:\n{sections_text}"]
        if enrichment_block:
            parts.append(enrichment_block)
        parts.append(src_text)
        return "\n\n".join(parts).strip()

    # Pass 1: full findings including details
    sections_text = _render_sections_block(report, include_details=True)
    prompt = _assemble(sections_text, source_block)
    if len(prompt) <= max_chars:
        return prompt

    # Pass 2: trim finding details first
    sections_text = _render_sections_block(report, include_details=False)
    prompt = _assemble(sections_text, source_block)
    if len(prompt) <= max_chars:
        return prompt

    # Pass 3: trim finding summaries progressively
    for limit in (300, 160, 80):
        sections_text = _render_sections_block(
            report,
            include_details=False,
            max_summary_chars=limit,
        )
        prompt = _assemble(sections_text, source_block)
        if len(prompt) <= max_chars:
            return prompt

    # Pass 4: hard cap sections block while preserving header and source index
    overhead = len(header) + len(source_block) + 32
    remaining = max(0, max_chars - overhead)
    if remaining > 0:
        trimmed_sections = sections_text[:remaining].rstrip()
        prompt = _assemble(trimmed_sections, source_block)
        if len(prompt) <= max_chars:
            return prompt

    return prompt[:max_chars]


def _validate_insights_draft(draft: InsightsDraft, valid_source_ids: set[str]) -> Insights:
    """Validate insight citations against `valid_source_ids`; mark uncited items unverified."""
    validated_items: list[Insight] = []
    for item in draft.items:
        deduped: list[str] = []
        seen: set[str] = set()
        for sid in item.source_ids:
            clean = sid.strip()
            if clean in valid_source_ids and clean not in seen:
                deduped.append(clean)
                seen.add(clean)
        validated_items.append(
            Insight(
                kind=item.kind,
                title=item.title.strip(),
                text=item.text.strip(),
                source_ids=deduped,
                unverified=len(deduped) == 0,
            )
        )
    return Insights(headline=draft.headline.strip(), items=validated_items)


async def build_insights(report: Report, provider: LLMProvider | None) -> Insights | None:
    """Synthesize validated report-level insights, or return None if unavailable/empty/failed."""
    if provider is None:
        return None
    if not any(section.findings for section in report.sections):
        return None

    digest = build_insights_digest(report)
    try:
        draft = await provider.generate(
            system=INSIGHTS_SYSTEM_PROMPT,
            user=digest,
            schema=InsightsDraft,
        )
    except (LLMError, Refusal):
        logger.debug("Skipping insights generation due to LLM error or refusal.", exc_info=True)
        return None

    return _validate_insights_draft(draft, set(report.sources.keys()))


def fallback_insights(report: Report) -> Insights | None:
    """Fallback for evidence-only reports: build on_the_horizon items from Phase 3 recruiting trials."""
    recruiting_p3 = [
        t
        for t in report.pipeline_trials
        if t.phase == "Phase 3"
        and (t.status or "").strip().upper()
        in {"RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION"}
    ]
    if not recruiting_p3:
        return None

    items: list[Insight] = []
    for trial in recruiting_p3[:3]:
        interventions = ", ".join(trial.interventions[:3])
        parts = [f"{trial.phase} trial ({trial.status.replace('_', ' ').lower()})"]
        if interventions:
            parts.append(f"evaluating {interventions}")
        if trial.completion_date:
            parts.append(f"with primary completion listed as {trial.completion_date}")
        text = " ".join(parts) + "."
        source_ids = [trial.nct_id] if trial.nct_id in report.sources else []
        items.append(
            Insight(
                kind="on_the_horizon",
                title=trial.title[:100].rstrip(),
                text=text,
                source_ids=source_ids,
                unverified=len(source_ids) == 0,
            )
        )

    headline = (
        f"Evidence-only report on {report.topic} with {len(recruiting_p3)} "
        "recruiting Phase 3 clinical trial(s) in the pipeline."
    )
    return Insights(headline=headline, items=items)
