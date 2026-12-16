"""Deterministic mock LLM provider for offline tests and demos."""

from __future__ import annotations

import re
from typing import TypeVar

from pydantic import BaseModel

from aims.llm.base import Refusal
from aims.models import (
    ChatAnswer,
    EvidenceLevel,
    FindingDraft,
    InsightDraft,
    InsightKind,
    InsightsDraft,
    SectionDraft,
)

T = TypeVar("T", bound=BaseModel)

SOURCE_LINE_RE = re.compile(
    r"^\[\d+\]\s+ID:\s+(?P<id>[^\s|]+)\s*\|\s*Title:\s*(?P<title>[^|\n]+)",
    re.MULTILINE,
)
PROMPT_SOURCE_ID_RE = re.compile(r"PMID:\d+|NCT\d+|FDA:[\w:-]+|PUBCHEM:\d+|EPMC:[\w:]+|OT:[\w_]+")
CATEGORIES_RE = re.compile(r"^Enabled categories:\s*(?P<cats>.+)$", re.MULTILINE)
SECTION_TITLE_RE = re.compile(r"^Section:\s*(?P<title>.+)$", re.MULTILINE)
TOPIC_RE = re.compile(r"^Topic:\s*(?P<topic>.+)$", re.MULTILINE)
QUESTION_RE = re.compile(r"^Current Question:\s*\n(?P<q>.+)$", re.MULTILINE)

_MOCK_INSIGHT_KINDS: tuple[InsightKind, ...] = (
    "takeaway",
    "breakthrough",
    "practice_point",
    "controversy",
    "open_question",
    "takeaway",
)


def _extract_prompt_source_ids(text: str) -> list[str]:
    """Return unique source IDs discovered in a prompt in order of appearance."""
    seen: set[str] = set()
    ordered: list[str] = []
    for match in PROMPT_SOURCE_ID_RE.finditer(text):
        sid = match.group(0).rstrip(":-")
        if sid and sid not in seen:
            seen.add(sid)
            ordered.append(sid)
    return ordered


class MockLLMProvider:
    """Deterministic provider that synthesizes findings strictly from supplied prompt sources."""

    name = "mock"

    def __init__(
        self,
        *,
        model: str = "mock-deterministic-v2",
        inject_invalid_source_id: str | None = None,
        only_invalid_citation: bool = False,
        refuse: bool = False,
    ) -> None:
        self.model = model
        self.inject_invalid_source_id = inject_invalid_source_id
        self.only_invalid_citation = only_invalid_citation
        self.refuse = refuse

    def _pick_ids(self, candidates: list[str], *, limit: int = 1, offset: int = 0) -> list[str]:
        if self.only_invalid_citation:
            return [self.inject_invalid_source_id or "PMID:999999999"]
        if not candidates:
            return [self.inject_invalid_source_id] if self.inject_invalid_source_id else []
        picked: list[str] = []
        for i in range(min(limit, len(candidates))):
            sid = candidates[(offset + i) % len(candidates)]
            if sid not in picked:
                picked.append(sid)
        if self.inject_invalid_source_id:
            picked.append(self.inject_invalid_source_id)
        return picked

    def _generate_insights(self, user: str) -> InsightsDraft:
        topic_match = TOPIC_RE.search(user)
        topic = topic_match.group("topic").strip() if topic_match else "the topic"
        found_ids = _extract_prompt_source_ids(user)

        items: list[InsightDraft] = []
        for idx, kind in enumerate(_MOCK_INSIGHT_KINDS):
            cited = self._pick_ids(found_ids, limit=1, offset=idx)
            cite_note = f" ({', '.join(cited)})" if cited else ""
            items.append(
                InsightDraft(
                    kind=kind,
                    title=f"{kind.replace('_', ' ').title()} for {topic} #{idx + 1}",
                    text=(
                        f"Deterministic {kind.replace('_', ' ')} synthesized strictly from "
                        f"the provided report digest for {topic}{cite_note}."
                    ),
                    source_ids=cited,
                )
            )
        headline = (
            f"Evidence-grounded summary for {topic} synthesized from "
            f"{len(found_ids)} cited source(s)."
        )
        return InsightsDraft(headline=headline, items=items)

    def _generate_chat_answer(self, user: str) -> ChatAnswer:
        topic_match = TOPIC_RE.search(user)
        topic = topic_match.group("topic").strip() if topic_match else "the report topic"
        q_match = QUESTION_RE.search(user)
        question = q_match.group("q").strip() if q_match else "your question"
        found_ids = _extract_prompt_source_ids(user)
        cited = self._pick_ids(found_ids, limit=3, offset=0)

        if cited:
            inline = " ".join(f"[{sid}]" for sid in cited)
            answer_text = (
                f"Based on the {topic} report regarding '{question[:120]}', "
                f"the retrieved sources document relevant evidence {inline}."
            )
            outside = False
        else:
            answer_text = (
                f"The {topic} report does not contain cited sources answering this question. "
                "Consider running a targeted report or additional sections."
            )
            outside = True

        return ChatAnswer(
            answer=answer_text,
            source_ids=cited,
            followups=[
                f"What clinical trials are listed for {topic}?",
                f"Which findings for {topic} have established evidence?",
                f"What open questions remain in the {topic} report?",
            ],
            outside_report=outside,
        )

    async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
        if self.refuse:
            raise Refusal("Mock provider configured to refuse.")

        if issubclass(schema, InsightsDraft):
            draft_insights = self._generate_insights(user)
            return schema.model_validate(draft_insights.model_dump())

        if issubclass(schema, ChatAnswer):
            chat_answer = self._generate_chat_answer(user)
            return schema.model_validate(chat_answer.model_dump())

        sources = [
            (m.group("id").strip(), m.group("title").strip()) for m in SOURCE_LINE_RE.finditer(user)
        ]
        topic_match = TOPIC_RE.search(user)
        topic = topic_match.group("topic").strip() if topic_match else "the topic"
        sec_match = SECTION_TITLE_RE.search(user)
        section_title = sec_match.group("title").strip() if sec_match else "this section"

        cat_match = CATEGORIES_RE.search(user)
        categories = (
            [c.strip().lower() for c in cat_match.group("cats").split(",") if c.strip()]
            if cat_match
            else []
        )

        findings: list[FindingDraft] = []
        if sources:
            for idx, (sid, title) in enumerate(sources[:3]):
                category = categories[idx % len(categories)] if categories else None
                evidence = EvidenceLevel.established if idx == 0 else EvidenceLevel.emerging
                if category in {"homeopathic", "alternative"}:
                    evidence = EvidenceLevel.insufficient

                cited: list[str]
                if self.only_invalid_citation:
                    cited = [self.inject_invalid_source_id or "PMID:999999999"]
                else:
                    cited = [sid]
                    if self.inject_invalid_source_id:
                        cited.append(self.inject_invalid_source_id)

                findings.append(
                    FindingDraft(
                        title=title[:120],
                        summary=(
                            f"Evidence synthesized for {topic} ({section_title}) based on "
                            f"retrieved source {sid}."
                        ),
                        details=[
                            f"Primary evidence record: {title}.",
                            f"Citation verified against retrieved dataset ({sid}).",
                        ],
                        evidence_level=evidence,
                        category=category,
                        source_ids=cited,
                    )
                )

        summary = (
            f"Synthesized {len(findings)} evidence-grounded finding(s) for {topic} under "
            f"{section_title} from {len(sources)} retrieved source(s)."
            if sources
            else f"No retrieved sources were available for {topic} in {section_title}."
        )
        draft = SectionDraft(summary=summary, findings=findings)
        return schema.model_validate(draft.model_dump())
