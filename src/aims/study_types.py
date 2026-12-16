"""Study design classification from PubMed / Europe PMC publication types."""

from __future__ import annotations

STUDY_TYPE_ORDER: list[str] = [
    "guideline",
    "meta_analysis",
    "systematic_review",
    "rct",
    "clinical_trial",
    "observational",
    "review",
    "case_report",
    "preprint",
    "other",
]

STUDY_TYPE_LABELS: dict[str, str] = {
    "guideline": "Guideline",
    "meta_analysis": "Meta-analysis",
    "systematic_review": "Systematic review",
    "rct": "Randomized trial",
    "clinical_trial": "Clinical trial",
    "observational": "Observational study",
    "review": "Review",
    "case_report": "Case report",
    "preprint": "Preprint",
    "other": "Other",
}

_RANK: dict[str, int] = {kind: idx for idx, kind in enumerate(STUDY_TYPE_ORDER)}


def _classify_single(pub_type: str) -> str | None:
    lowered = " ".join(pub_type.strip().lower().split())
    if not lowered:
        return None
    if (
        "practice guideline" in lowered
        or lowered == "guideline"
        or "consensus development conference" in lowered
    ):
        return "guideline"
    if "meta-analysis" in lowered or "meta analysis" in lowered:
        return "meta_analysis"
    if "systematic review" in lowered:
        return "systematic_review"
    if (
        "randomized controlled trial" in lowered
        or "randomised controlled trial" in lowered
        or "pragmatic clinical trial" in lowered
        or "equivalence trial" in lowered
    ):
        return "rct"
    if (
        lowered.startswith("clinical trial")
        or "controlled clinical trial" in lowered
        or "adaptive clinical trial" in lowered
        or lowered == "clinical study"
    ):
        return "clinical_trial"
    if (
        "observational study" in lowered
        or "comparative study" in lowered
        or "multicenter study" in lowered
        or "cohort" in lowered
    ):
        return "observational"
    if lowered == "review":
        return "review"
    if "case report" in lowered:
        return "case_report"
    if "preprint" in lowered:
        return "preprint"
    return None


def classify_study_type(publication_types: list[str], *, is_preprint: bool = False) -> str:
    """Map PubMed/Europe PMC publication types to the highest-ranked study design."""
    matches: set[str] = set()
    for pt in publication_types or []:
        kind = _classify_single(str(pt))
        if kind is not None:
            matches.add(kind)
    if is_preprint:
        matches.add("preprint")
    if not matches:
        return "other"
    return min(matches, key=lambda kind: _RANK.get(kind, len(STUDY_TYPE_ORDER)))
