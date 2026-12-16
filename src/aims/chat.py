"""Per-report grounded Q&A chat and persistent atomic chat history."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from aims.llm.base import LLMProvider, Refusal
from aims.models import ChatAnswer, ChatMessage, Report, Source

CHAT_HISTORY_FILENAME = "chat.json"
MAX_CHAT_CONTEXT_CHARS = 80_000
MAX_HISTORY_TURNS = 8
MAX_STORED_MESSAGES = 200
MAX_QUESTION_CHARS = 2_000
DEFAULT_SNIPPET_CHARS = 400

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HISTORY_ADAPTER = TypeAdapter(list[ChatMessage])

CHAT_SYSTEM_PROMPT = """You are a careful biomedical research assistant answering questions strictly about a single generated report.

Rules you MUST follow without exception:
1. Answer ONLY from the provided Report Context. Do NOT use outside memory or invent facts, dosages, trial results, or citations.
2. Cite exact source IDs inline like [PMID:12345678] or [NCT01234567] whenever stating facts, and list every cited source ID in `source_ids`.
3. If the report does not contain the answer, say so plainly, set `outside_report` to true, and suggest which section or new report topic to run instead of answering from memory.
4. Never give patient-specific medical advice, diagnosis, or individualized treatment recommendations. For personal medical questions, explain what the report's sources say in general and recommend consulting a qualified clinician.
5. Be concise: use short paragraphs or bullet points in clean Markdown."""


def validate_question(question: str) -> str:
    """Strip control characters and enforce a 1–2000 character length bound."""
    cleaned = _CONTROL_CHARS_RE.sub("", question)
    cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ").strip()
    if not cleaned:
        raise ValueError("Question must not be empty.")
    if len(cleaned) > MAX_QUESTION_CHARS:
        raise ValueError(f"Question must be at most {MAX_QUESTION_CHARS} characters.")
    return cleaned


def _collect_cited_ids(report: Report) -> set[str]:
    cited: set[str] = set()
    if report.insights is not None:
        for item in report.insights.items:
            cited.update(sid for sid in item.source_ids if sid in report.sources)
    for section in report.sections:
        for finding in section.findings:
            cited.update(sid for sid in finding.source_ids if sid in report.sources)
        cited.update(sid for sid in section.source_ids if sid in report.sources)
    return cited


def _format_source_entry(src: Source, *, snippet_chars: int) -> str:
    meta_parts: list[str] = []
    if src.journal:
        meta_parts.append(src.journal)
    if src.year:
        meta_parts.append(str(src.year))
    meta_suffix = f" ({' '.join(meta_parts)})" if meta_parts else ""
    line = f"- {src.id} — {src.title}{meta_suffix}"
    if snippet_chars > 0 and src.snippet:
        snippet = src.snippet.strip()
        if len(snippet) > snippet_chars:
            snippet = snippet[: snippet_chars - 1].rstrip() + "…"
        line += f"\n  Snippet: {snippet}"
    return line


def _render_report_body(report: Report, *, max_finding_summary: int | None = None) -> str:
    parts: list[str] = [
        f"Topic: {report.topic}",
        f"Mode: {report.mode.value}",
    ]
    if report.overview:
        parts.append(f"Overview: {report.overview.strip()}")

    if report.insights is not None:
        ins_lines: list[str] = ["## Insights"]
        if report.insights.headline:
            ins_lines.append(f"Headline: {report.insights.headline.strip()}")
        for item in report.insights.items:
            ids = ", ".join(item.source_ids) if item.source_ids else "none"
            ins_lines.append(f"- [{item.kind}] {item.title}: {item.text} (sources: {ids})")
        parts.append("\n".join(ins_lines))

    if report.key_numbers:
        kn_lines = ["## Key Numbers"]
        for kn in report.key_numbers:
            note = f" — {kn.note}" if kn.note else ""
            kn_lines.append(f"- {kn.label}: {kn.value}{note}")
        parts.append("\n".join(kn_lines))

    if report.compound:
        comp_lines = ["## Compound Facts"]
        for key, val in report.compound.items():
            if val is not None and val != "":
                comp_lines.append(f"- {key}: {val}")
        if len(comp_lines) > 1:
            parts.append("\n".join(comp_lines))

    if report.sections:
        sec_lines = ["## Sections"]
        for section in report.sections:
            sec_lines.append(f"### {section.title}")
            if section.summary:
                sec_lines.append(f"Summary: {section.summary.strip()}")
            for finding in section.findings:
                ids = ", ".join(finding.source_ids) if finding.source_ids else "none"
                summary = finding.summary.strip()
                if max_finding_summary is not None and len(summary) > max_finding_summary:
                    summary = summary[: max_finding_summary - 1].rstrip() + "…"
                sec_lines.append(
                    f"- {finding.title} [{finding.evidence_level.value}] ({ids}): {summary}"
                )
        parts.append("\n".join(sec_lines))

    if report.trials:
        trial_lines = ["## Clinical Trials"]
        for trial in report.trials:
            phase_str = ", ".join(trial.phases) if trial.phases else "N/A"
            trial_lines.append(
                f"- {trial.nct_id} — {trial.title} | Status: {trial.status} | Phase: {phase_str}"
            )
        parts.append("\n".join(trial_lines))

    if report.approvals:
        app_lines = ["## FDA Drug Approvals (Drugs@FDA, US only)"]
        for approval in report.approvals[:15]:
            label = approval.brand_name or approval.generic_name or approval.application_number
            sid = f"FDA-APP:{approval.application_number}"
            meta: list[str] = [sid]
            if approval.generic_name and approval.generic_name.lower() != label.lower():
                meta.append(approval.generic_name)
            if approval.approval_date:
                meta.append(f"approved {approval.approval_date}")
            if approval.sponsor:
                meta.append(approval.sponsor)
            app_lines.append(f"- {label} ({' | '.join(meta)})")
        parts.append("\n".join(app_lines))

    if report.pipeline_trials:
        pipe_lines = ["## Late-Stage Pipeline Trials"]
        for trial in report.pipeline_trials[:20]:
            interventions = ", ".join(trial.interventions[:3]) if trial.interventions else "N/A"
            comp = f" | Est. completion: {trial.completion_date}" if trial.completion_date else ""
            pipe_lines.append(
                f"- {trial.nct_id} — {trial.title} | {trial.phase} | {trial.status} | Interventions: {interventions}{comp}"
            )
        parts.append("\n".join(pipe_lines))

    if report.funded_projects:
        nih_lines = ["## NIH-Funded Research Projects"]
        for proj in report.funded_projects[:10]:
            amt = f" | ${proj.award_amount:,}" if proj.award_amount is not None else ""
            fy = f" | FY{proj.fiscal_year}" if proj.fiscal_year is not None else ""
            org = f" | {proj.organization}" if proj.organization else ""
            nih_lines.append(f"- NIH:{proj.project_num} — {proj.title}{org}{fy}{amt}")
        parts.append("\n".join(nih_lines))

    if report.patient_resources:
        pat_lines = ["## Patient Resources (MedlinePlus)"]
        for res in report.patient_resources[:5]:
            pat_lines.append(f"- {res.title} ({res.organization}): {res.url}")
        parts.append("\n".join(pat_lines))

    return "\n\n".join(parts).strip()


def _render_source_index(
    report: Report,
    *,
    cited_ids: set[str],
    cited_snippet_chars: int,
    uncited_snippet_chars: int,
    include_uncited: bool = True,
) -> str:
    ordered_ids = report.ordered_source_ids()
    lines = ["## Source Index"]
    for sid in ordered_ids:
        src = report.sources.get(sid)
        if src is None:
            continue
        is_cited = sid in cited_ids
        if not is_cited and not include_uncited:
            continue
        snip_len = cited_snippet_chars if is_cited else uncited_snippet_chars
        lines.append(_format_source_entry(src, snippet_chars=snip_len))
    return "\n".join(lines)


def build_chat_context(
    report: Report,
    *,
    max_chars: int = MAX_CHAT_CONTEXT_CHARS,
) -> str:
    """Build a report context string budgeted around `max_chars`, dropping uncited snippets first."""
    cited_ids = _collect_cited_ids(report)
    body = _render_report_body(report)

    # Budget tiers: drop uncited source snippets first, then uncited entries, then cited snippets.
    tiers = [
        (DEFAULT_SNIPPET_CHARS, DEFAULT_SNIPPET_CHARS, True),
        (DEFAULT_SNIPPET_CHARS, 0, True),
        (DEFAULT_SNIPPET_CHARS, 0, False),
        (200, 0, False),
        (0, 0, False),
    ]
    for cited_snip, uncited_snip, include_uncited in tiers:
        src_index = _render_source_index(
            report,
            cited_ids=cited_ids,
            cited_snippet_chars=cited_snip,
            uncited_snippet_chars=uncited_snip,
            include_uncited=include_uncited,
        )
        candidate = f"{body}\n\n{src_index}".strip()
        if len(candidate) <= max_chars:
            return candidate

    # Final fallback: trim finding summaries and cap length
    compact_body = _render_report_body(report, max_finding_summary=180)
    src_index = _render_source_index(
        report,
        cited_ids=cited_ids,
        cited_snippet_chars=0,
        uncited_snippet_chars=0,
        include_uncited=False,
    )
    combined = f"{compact_body}\n\n{src_index}".strip()
    return combined[:max_chars]


def _build_chat_user_prompt(
    report: Report,
    question: str,
    history: list[ChatMessage],
) -> str:
    context = build_chat_context(report)
    parts = [f"Report Context:\n{context}"]

    recent = history[-MAX_HISTORY_TURNS:]
    if recent:
        hist_lines = ["Conversation History:"]
        for msg in recent:
            speaker = "User" if msg.role == "user" else "Assistant"
            hist_lines.append(f"{speaker}: {msg.content}")
        parts.append("\n".join(hist_lines))

    parts.append(f"Current Question:\n{question}")
    return "\n\n".join(parts)


async def answer_question(
    report: Report,
    provider: LLMProvider,
    question: str,
    history: list[ChatMessage],
) -> ChatMessage:
    """Answer a user question grounded strictly in `report` using the last 8 history turns."""
    clean_question = validate_question(question)
    user_prompt = _build_chat_user_prompt(report, clean_question, history)

    try:
        draft = await provider.generate(
            system=CHAT_SYSTEM_PROMPT,
            user=user_prompt,
            schema=ChatAnswer,
        )
    except Refusal:
        return ChatMessage(
            role="assistant",
            content="The language model declined to answer this question.",
            source_ids=[],
            followups=[],
            provider=provider.name,
        )

    valid_ids = set(report.sources.keys())
    deduped_ids: list[str] = []
    seen: set[str] = set()
    for sid in draft.source_ids:
        clean_sid = sid.strip()
        if clean_sid in valid_ids and clean_sid not in seen:
            deduped_ids.append(clean_sid)
            seen.add(clean_sid)

    followups = [q.strip() for q in draft.followups if q.strip()][:3]
    content = draft.answer.strip()
    if draft.outside_report and not content:
        content = (
            "This report does not contain enough information to answer that question. "
            "Consider running a new report or additional sections on that topic."
        )

    return ChatMessage(
        role="assistant",
        content=content,
        source_ids=deduped_ids,
        followups=followups,
        provider=provider.name,
    )


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def load_history(report_dir: Path) -> list[ChatMessage]:
    """Load persisted chat history from `<report_dir>/chat.json`."""
    path = report_dir / CHAT_HISTORY_FILENAME
    if not path.is_file():
        return []
    try:
        raw = path.read_text(encoding="utf-8")
        if not raw.strip():
            return []
        return _HISTORY_ADAPTER.validate_json(raw)
    except (OSError, ValueError, ValidationError):
        return []


def append_history(report_dir: Path, *messages: ChatMessage) -> None:
    """Append one or more messages to `<report_dir>/chat.json` atomically (capped at 200)."""
    if not messages:
        return
    existing = load_history(report_dir)
    combined = [*existing, *messages][-MAX_STORED_MESSAGES:]
    payload = json.dumps(
        [msg.model_dump(mode="json") for msg in combined],
        indent=2,
    )
    _atomic_write_text(report_dir / CHAT_HISTORY_FILENAME, payload)


def clear_history(report_dir: Path) -> None:
    """Delete persisted chat history for a report if present."""
    (report_dir / CHAT_HISTORY_FILENAME).unlink(missing_ok=True)
