"""Offline unit tests for report-level insights synthesis and per-report chat."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

import pytest
from pydantic import BaseModel

from aims.chat import (
    MAX_STORED_MESSAGES,
    answer_question,
    append_history,
    build_chat_context,
    clear_history,
    load_history,
    validate_question,
)
from aims.insights import build_insights, build_insights_digest, fallback_insights
from aims.llm.base import LLMError, Refusal
from aims.llm.mock import MockLLMProvider
from aims.models import (
    ChatAnswer,
    ChatMessage,
    EvidenceLevel,
    Finding,
    Insight,
    InsightDraft,
    Insights,
    InsightsDraft,
    KeyNumber,
    Mode,
    Report,
    Section,
    Source,
    Trial,
)

T = TypeVar("T", bound=BaseModel)


class _StubProvider:
    """Minimal recording LLMProvider stub for deterministic unit testing."""

    name = "stub"
    model = "stub-v1"

    def __init__(
        self,
        *,
        response: BaseModel | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[tuple[str, str, type[BaseModel]]] = []

    async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
        self.calls.append((system, user, schema))
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return schema.model_validate(self.response.model_dump())


def _sample_report(*, with_findings: bool = True) -> Report:
    src1 = Source(
        id="PMID:38000001",
        kind="pubmed",
        title="Targeted therapy outcomes in non-small cell lung cancer",
        url="https://pubmed.ncbi.nlm.nih.gov/38000001/",
        year=2024,
        journal="NEJM",
        snippet="Osimertinib improved progression-free survival in EGFR-mutated NSCLC.",
    )
    src2 = Source(
        id="NCT05551234",
        kind="clinicaltrials",
        title="Phase 3 Trial of Novel EGFR Inhibitor",
        url="https://clinicaltrials.gov/study/NCT05551234",
        year=2025,
        snippet="Recruiting multicenter Phase 3 randomized study evaluating progression-free survival.",
    )
    src3 = Source(
        id="FDA:abc-123:dosage",
        kind="openfda",
        title="FDA Prescribing Information — Dosage",
        url="https://api.fda.gov/drug/label.json",
        snippet="Standard adult dosage guidelines from FDA labeling.",
    )
    uncited = Source(
        id="PMID:39999999",
        kind="pubmed",
        title="Uncited background article",
        url="https://pubmed.ncbi.nlm.nih.gov/39999999/",
        year=2020,
        journal="BMJ",
        snippet="UNCITED_SNIPPET_MARKER " + ("z" * 350),
    )

    findings = (
        [
            Finding(
                title="EGFR targeted therapy improves survival",
                summary="Third-generation EGFR TKIs significantly improved progression-free survival.",
                details=["Median PFS improved versus first-generation comparators."],
                evidence_level=EvidenceLevel.established,
                source_ids=["PMID:38000001", "FDA:abc-123:dosage"],
            )
        ]
        if with_findings
        else []
    )
    sections = [
        Section(
            key="overview",
            title="Overview",
            description="Clinical overview",
            summary="NSCLC management increasingly relies on molecular profiling.",
            findings=findings,
            source_ids=["PMID:38000001", "FDA:abc-123:dosage"] if with_findings else [],
            status="ok",
        )
    ]
    return Report(
        topic="Lung Cancer",
        mode=Mode.medical,
        provider="mock",
        model="mock-v2",
        overview="Evidence-grounded overview of Lung Cancer.",
        sections=sections,
        sources={s.id: s for s in (src1, src2, src3, uncited)},
        trials=[
            Trial(
                nct_id="NCT05551234",
                title="Phase 3 Trial of Novel EGFR Inhibitor",
                status="RECRUITING",
                phases=["PHASE3"],
                url="https://clinicaltrials.gov/study/NCT05551234",
            )
        ],
        compound={"cid": 4091, "formula": "C4H11N5"},
        key_numbers=[KeyNumber(label="Registered trials", value="1", note="ClinicalTrials.gov")],
        insights=Insights(
            headline="Molecularly guided therapy improves outcomes in EGFR-mutated NSCLC.",
            items=[
                Insight(
                    kind="takeaway",
                    title="Targeted therapy benefit",
                    text="EGFR TKIs improve PFS in EGFR-mutated disease.",
                    source_ids=["PMID:38000001"],
                )
            ],
        ),
    )


async def test_build_insights_validates_ids_and_marks_unverified() -> None:
    report = _sample_report()
    draft = InsightsDraft(
        headline="EGFR-targeted therapy is the primary advance in this report.",
        items=[
            InsightDraft(
                kind="takeaway",
                title="Validated mixed citations",
                text="Supported by clinical trial and FDA labeling.",
                source_ids=[
                    "PMID:38000001",
                    "PMID:00000000",
                    "PMID:38000001",
                    "FDA:abc-123:dosage",
                ],
            ),
            InsightDraft(
                kind="open_question",
                title="Only unknown citations",
                text="Long-term resistance mechanisms remain under study.",
                source_ids=["PMID:99999998", "FAKE:1"],
            ),
            InsightDraft(
                kind="controversy",
                title="No citations provided",
                text="Optimal sequencing after progression is debated.",
                source_ids=[],
            ),
        ],
    )
    stub = _StubProvider(response=draft)

    insights = await build_insights(report, stub)

    assert insights is not None
    assert insights.headline == draft.headline
    assert len(insights.items) == 3

    assert insights.items[0].source_ids == ["PMID:38000001", "FDA:abc-123:dosage"]
    assert insights.items[0].unverified is False

    assert insights.items[1].source_ids == []
    assert insights.items[1].unverified is True

    assert insights.items[2].source_ids == []
    assert insights.items[2].unverified is True

    # Prompt includes cited sources and excludes uncited source from index
    assert len(stub.calls) == 1
    _, prompt, _ = stub.calls[0]
    assert "PMID:38000001 — Targeted therapy outcomes" in prompt
    assert "PMID:39999999" not in prompt


async def test_build_insights_returns_none_for_no_provider_empty_or_errors() -> None:
    report = _sample_report()
    empty_report = _sample_report(with_findings=False)

    assert await build_insights(report, None) is None
    assert await build_insights(empty_report, MockLLMProvider()) is None
    assert await build_insights(report, _StubProvider(error=LLMError("boom"))) is None
    assert await build_insights(report, _StubProvider(error=Refusal("declined"))) is None
    assert fallback_insights(report) is None


async def test_build_insights_with_mock_provider_cites_prompt_ids() -> None:
    report = _sample_report()
    insights = await build_insights(report, MockLLMProvider())

    assert insights is not None
    assert insights.headline
    assert 6 <= len(insights.items) <= 10
    assert all(not item.unverified for item in insights.items)
    assert all(set(item.source_ids) <= set(report.sources.keys()) for item in insights.items)


def test_build_insights_digest_trims_details_first_under_budget() -> None:
    report = _sample_report()
    report.sections[0].findings[0].details = ["DETAIL_MARKER " + ("x" * 2_000)]

    small_digest = build_insights_digest(report, max_chars=900)
    assert len(small_digest) <= 900
    assert "DETAIL_MARKER" not in small_digest
    assert "PMID:38000001" in small_digest


async def test_chat_context_drops_unknown_ids_and_trims_history_to_8() -> None:
    report = _sample_report()
    stub = _StubProvider(
        response=ChatAnswer(
            answer="EGFR TKIs improved PFS [PMID:38000001].",
            source_ids=["PMID:38000001", "PMID:40404040", "PMID:38000001"],
            followups=["Q1?", "Q2?", "Q3?", "Q4 should be trimmed?"],
            outside_report=False,
        )
    )
    history = [
        ChatMessage(role="user" if i % 2 == 0 else "assistant", content=f"HIST_TURN_{i:02d}")
        for i in range(12)
    ]

    reply = await answer_question(report, stub, "What does the report say about EGFR?\x00", history)

    assert reply.role == "assistant"
    assert reply.provider == "stub"
    assert reply.source_ids == ["PMID:38000001"]
    assert reply.followups == ["Q1?", "Q2?", "Q3?"]

    assert len(stub.calls) == 1
    _, prompt, _ = stub.calls[0]
    assert "EGFR targeted therapy improves survival" in prompt
    assert "NCT05551234" in prompt
    assert "Registered trials: 1" in prompt
    assert "formula: C4H11N5" in prompt
    # Only last 8 turns (indices 4..11) are kept
    for old_idx in range(4):
        assert f"HIST_TURN_{old_idx:02d}" not in prompt
    for kept_idx in range(4, 12):
        assert f"HIST_TURN_{kept_idx:02d}" in prompt


def test_chat_context_drops_uncited_snippets_first_when_over_budget() -> None:
    report = _sample_report()
    context = build_chat_context(report, max_chars=1_600)
    assert len(context) <= 1_600
    assert "UNCITED_SNIPPET_MARKER" not in context
    assert "Osimertinib improved progression-free survival" in context


async def test_chat_outside_report_passthrough_refusal_and_llm_error() -> None:
    report = _sample_report()

    outside_stub = _StubProvider(
        response=ChatAnswer(
            answer="This report does not cover pediatric dosing; try running a pediatric report.",
            source_ids=[],
            followups=["Run a report on pediatric NSCLC?"],
            outside_report=True,
        )
    )
    msg = await answer_question(report, outside_stub, "What is the pediatric dose?", [])
    assert msg.role == "assistant"
    assert "does not cover pediatric dosing" in msg.content
    assert msg.source_ids == []
    assert msg.followups == ["Run a report on pediatric NSCLC?"]

    refusal_msg = await answer_question(
        report,
        _StubProvider(error=Refusal("nope")),
        "Question?",
        [],
    )
    assert refusal_msg.role == "assistant"
    assert "declined" in refusal_msg.content.lower()
    assert refusal_msg.source_ids == []

    with pytest.raises(LLMError, match="network failed"):
        await answer_question(
            report,
            _StubProvider(error=LLMError("network failed")),
            "Question?",
            [],
        )


async def test_chat_with_mock_provider() -> None:
    report = _sample_report()
    msg = await answer_question(report, MockLLMProvider(), "Summarize EGFR findings.", [])
    assert msg.role == "assistant"
    assert msg.provider == "mock"
    assert msg.source_ids
    assert set(msg.source_ids) <= set(report.sources.keys())
    assert len(msg.followups) <= 3


def test_validate_question_sanitizes_and_bounds() -> None:
    assert validate_question("  Hello\x00\x07\nworld  ") == "Hello world"
    with pytest.raises(ValueError, match="empty"):
        validate_question("  \x00\x1f  ")
    with pytest.raises(ValueError, match="2000"):
        validate_question("a" * 2001)


def test_chat_history_roundtrip_cap_and_clear(tmp_path: Path) -> None:
    report_dir = tmp_path / "medical" / "lung-cancer"
    assert load_history(report_dir) == []

    m1 = ChatMessage(role="user", content="First question")
    m2 = ChatMessage(
        role="assistant",
        content="First answer",
        source_ids=["PMID:38000001"],
        followups=["Next?"],
        provider="mock",
    )
    append_history(report_dir, m1, m2)
    loaded = load_history(report_dir)
    assert len(loaded) == 2
    assert loaded[0].content == "First question"
    assert loaded[1].source_ids == ["PMID:38000001"]

    # Exceed 200-message cap
    bulk = [ChatMessage(role="user", content=f"msg-{i}") for i in range(210)]
    append_history(report_dir, *bulk)
    capped = load_history(report_dir)
    assert len(capped) == MAX_STORED_MESSAGES
    assert capped[0].content == "msg-10"
    assert capped[-1].content == "msg-209"

    clear_history(report_dir)
    assert load_history(report_dir) == []
    assert not (report_dir / "chat.json").exists()


def test_fallback_insights_on_the_horizon_and_chat_v31_context() -> None:
    from aims.models import DrugApproval, FundedProject, PatientResource, PipelineTrial

    report = _sample_report()
    report.pipeline_trials = [
        PipelineTrial(
            nct_id="NCT09990001",
            title="Phase 3 Novel Inhibitor Study",
            phase="Phase 3",
            status="RECRUITING",
            interventions=["NovelInhibitor"],
            completion_date="2028-06",
            url="https://clinicaltrials.gov/study/NCT09990001",
        )
    ]
    report.sources["NCT09990001"] = Source(
        id="NCT09990001",
        kind="clinicaltrials",
        title="Phase 3 Novel Inhibitor Study",
        url="https://clinicaltrials.gov/study/NCT09990001",
    )
    report.approvals = [
        DrugApproval(
            application_number="NDA208065",
            brand_name="TAGRISSO",
            generic_name="OSIMERTINIB",
            approval_date="2015-11-13",
            sponsor="ASTRAZENECA",
        )
    ]
    report.funded_projects = [
        FundedProject(
            project_num="R01CA123456-01",
            title="Resistance Pathways",
            organization="Example Center",
            fiscal_year=2025,
            award_amount=1_500_000,
        )
    ]
    report.patient_resources = [
        PatientResource(
            title="Lung Cancer",
            summary="Plain-language guide.",
            url="https://medlineplus.gov/lungcancer.html",
            organization="MedlinePlus",
        )
    ]

    fb = fallback_insights(report)
    assert fb is not None
    assert len(fb.items) == 1
    assert fb.items[0].kind == "on_the_horizon"
    assert fb.items[0].source_ids == ["NCT09990001"]
    assert not fb.items[0].unverified

    digest = build_insights_digest(report)
    assert "FDA-APP:NDA208065" in digest
    assert "NCT09990001" in digest

    ctx = build_chat_context(report)
    assert "FDA-APP:NDA208065" in ctx
    assert "NCT09990001" in ctx
    assert "NIH:R01CA123456-01" in ctx
    assert "https://medlineplus.gov/lungcancer.html" in ctx
