"""ClinicalTrials.gov API v2 async client and parser."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from aims.models import Mode, PipelineTrial, Source, Trial
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text

CLINICAL_TRIALS_URL = "https://clinicaltrials.gov/api/v2/studies"

PHASE_ORDER: tuple[str, ...] = (
    "Early Phase 1",
    "Phase 1",
    "Phase 1/2",
    "Phase 2",
    "Phase 2/3",
    "Phase 3",
    "Phase 4",
    "N/A",
)


@dataclass(slots=True)
class TrialsSummary:
    """Aggregated phase, status, and start-year counts from ClinicalTrials.gov."""

    total: int | None = None
    by_phase: dict[str, int] = field(default_factory=dict)
    by_status: dict[str, int] = field(default_factory=dict)
    by_start_year: dict[int, int] = field(default_factory=dict)
    fetched: int = 0


def normalize_phase(phases: list[str] | None) -> str:
    """Normalize ClinicalTrials.gov v2 phase codes into canonical human-readable labels."""
    if not phases:
        return "N/A"
    tokens: set[str] = set()
    for raw in phases:
        upper = str(raw or "").strip().upper()
        if not upper or upper == "NA" or upper == "N/A":
            continue
        for part in upper.replace("-", "_").split("/"):
            clean = part.strip().replace(" ", "_")
            if clean:
                tokens.add(clean)

    if not tokens:
        return "N/A"
    if "PHASE1" in tokens and "PHASE2" in tokens:
        return "Phase 1/2"
    if "PHASE2" in tokens and "PHASE3" in tokens:
        return "Phase 2/3"
    if "EARLY_PHASE1" in tokens:
        return "Early Phase 1"
    if "PHASE1" in tokens:
        return "Phase 1"
    if "PHASE2" in tokens:
        return "Phase 2"
    if "PHASE3" in tokens:
        return "Phase 3"
    if "PHASE4" in tokens:
        return "Phase 4"
    return "N/A"


def parse_trials_json(data: dict[str, Any]) -> list[Trial]:
    """Parse ClinicalTrials.gov v2 JSON payload into Trial models."""
    studies = data.get("studies") or []
    trials: list[Trial] = []
    for study in studies:
        protocol = study.get("protocolSection") or {}
        ident = protocol.get("identificationModule") or {}
        nct_id = str(ident.get("nctId") or "").strip()
        if not nct_id:
            continue
        title = (
            str(ident.get("briefTitle") or ident.get("officialTitle") or "").strip()
            or f"Study {nct_id}"
        )
        status_mod = protocol.get("statusModule") or {}
        status = str(status_mod.get("overallStatus") or "UNKNOWN").strip()

        design_mod = protocol.get("designModule") or {}
        phases = [str(p) for p in (design_mod.get("phases") or []) if p]

        conditions_mod = protocol.get("conditionsModule") or {}
        conditions = [str(c) for c in (conditions_mod.get("conditions") or []) if c]

        arms_mod = protocol.get("armsInterventionsModule") or {}
        interventions = [
            str(item.get("name")).strip()
            for item in (arms_mod.get("interventions") or [])
            if isinstance(item, dict) and item.get("name")
        ]

        desc_mod = protocol.get("descriptionModule") or {}
        summary = truncate_text(str(desc_mod.get("briefSummary") or ""), max_chars=800)

        trials.append(
            Trial(
                nct_id=nct_id,
                title=title,
                status=status,
                phases=phases,
                conditions=conditions,
                interventions=interventions,
                summary=summary,
                url=f"https://clinicaltrials.gov/study/{nct_id}",
            )
        )
    return trials


def trial_to_source(trial: Trial) -> Source:
    """Convert a Trial into a Source entry for unified references."""
    details = []
    if trial.status:
        details.append(f"Status: {trial.status}")
    if trial.phases:
        details.append(f"Phases: {', '.join(trial.phases)}")
    if trial.interventions:
        details.append(f"Interventions: {', '.join(trial.interventions[:5])}")
    if trial.summary:
        details.append(trial.summary)
    return Source(
        id=trial.nct_id,
        kind="clinicaltrials",
        title=trial.title,
        url=trial.url,
        snippet=truncate_text(" | ".join(details), max_chars=1500),
        publication_types=["Clinical Trial Registry"],
    )


class ClinicalTrialsClient:
    """Async client for ClinicalTrials.gov v2 REST API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(3.0)

    async def search(self, topic: str, *, mode: Mode, page_size: int = 10) -> list[Trial]:
        """Fetch registered studies by condition (medical mode) or intervention (research mode)."""
        query_param = "query.intr" if mode == Mode.research else "query.cond"
        params = {
            query_param: topic.strip(),
            "pageSize": str(page_size),
            "format": "json",
        }
        data = await self.http.get_json(
            CLINICAL_TRIALS_URL,
            params=params,
            rate_limiter=self.rate_limiter,
        )
        if not isinstance(data, dict):
            return []
        return parse_trials_json(data)

    async def summarize(
        self,
        topic: str,
        *,
        mode: Mode,
        max_studies: int = 300,
    ) -> TrialsSummary:
        """Paginate ClinicalTrials.gov v2 (up to max_studies) and aggregate phase/status/year."""
        clean = topic.strip()
        if not clean or max_studies <= 0:
            return TrialsSummary()

        query_param = "query.intr" if mode == Mode.research else "query.cond"
        summary = TrialsSummary()
        next_token: str | None = None

        while summary.fetched < max_studies:
            remaining = max_studies - summary.fetched
            page_size = min(100, remaining)
            params: dict[str, str] = {
                query_param: clean,
                "pageSize": str(page_size),
                "countTotal": "true",
                "fields": "NCTId,Phase,OverallStatus,StartDate",
                "format": "json",
            }
            if next_token:
                params["pageToken"] = next_token

            try:
                data = await self.http.get_json(
                    CLINICAL_TRIALS_URL,
                    params=params,
                    rate_limiter=self.rate_limiter,
                    allow_404=True,
                )
            except SourceError:
                break

            if not isinstance(data, dict):
                break

            if summary.total is None and data.get("totalCount") is not None:
                try:
                    summary.total = int(data["totalCount"])
                except (TypeError, ValueError):
                    summary.total = None

            studies = data.get("studies") or []
            if not studies:
                break

            for study in studies:
                if summary.fetched >= max_studies:
                    break
                if not isinstance(study, dict):
                    continue
                protocol = study.get("protocolSection") or {}
                design_mod = protocol.get("designModule") or {}
                phases = [str(p) for p in (design_mod.get("phases") or []) if p]
                phase_label = normalize_phase(phases)
                summary.by_phase[phase_label] = summary.by_phase.get(phase_label, 0) + 1

                status_mod = protocol.get("statusModule") or {}
                status = str(status_mod.get("overallStatus") or "UNKNOWN").strip() or "UNKNOWN"
                summary.by_status[status] = summary.by_status.get(status, 0) + 1

                start_struct = status_mod.get("startDateStruct") or {}
                start_date = str(start_struct.get("date") or "").strip()
                if len(start_date) >= 4 and start_date[:4].isdigit():
                    year = int(start_date[:4])
                    summary.by_start_year[year] = summary.by_start_year.get(year, 0) + 1

                summary.fetched += 1

            raw_token = data.get("nextPageToken")
            next_token = str(raw_token).strip() if raw_token else None
            if not next_token:
                break

        return summary

    async def pipeline(self, topic: str, *, limit: int = 25) -> list[PipelineTrial]:
        """Fetch late-stage (Phase 2/3) active or recently completed-with-results trials."""
        clean = topic.strip()
        if not clean or limit <= 0:
            return []

        active_statuses = {
            "RECRUITING",
            "NOT_YET_RECRUITING",
            "ACTIVE_NOT_RECRUITING",
            "ENROLLING_BY_INVITATION",
        }
        allowed_phases = {"Phase 2", "Phase 2/3", "Phase 3"}
        phase_rank = {"Phase 3": 0, "Phase 2/3": 1, "Phase 2": 2}
        cutoff_year = datetime.now(UTC).year - 5

        params = {
            "query.cond": clean,
            "filter.overallStatus": ",".join([*sorted(active_statuses), "COMPLETED"]),
            "filter.advanced": (
                "AREA[StudyType]INTERVENTIONAL AND (AREA[Phase]PHASE2 OR AREA[Phase]PHASE3)"
            ),
            "pageSize": str(min(100, max(limit * 3, 50))),
            "format": "json",
        }
        data = await self.http.get_json(
            CLINICAL_TRIALS_URL,
            params=params,
            rate_limiter=self.rate_limiter,
            allow_404=True,
        )
        if not isinstance(data, dict):
            return []

        studies = data.get("studies") or []
        results: list[PipelineTrial] = []
        for study in studies:
            if not isinstance(study, dict):
                continue
            protocol = study.get("protocolSection") or {}
            ident = protocol.get("identificationModule") or {}
            nct_id = str(ident.get("nctId") or "").strip()
            if not nct_id:
                continue

            design_mod = protocol.get("designModule") or {}
            study_type = str(design_mod.get("studyType") or "").strip().upper()
            if study_type and study_type != "INTERVENTIONAL":
                continue

            phases = [str(p) for p in (design_mod.get("phases") or []) if p]
            phase_label = normalize_phase(phases)
            if phase_label not in allowed_phases:
                continue

            status_mod = protocol.get("statusModule") or {}
            status = str(status_mod.get("overallStatus") or "").strip().upper()
            has_results = bool(study.get("hasResults"))

            if status == "COMPLETED":
                if not has_results:
                    continue
                results_date = str(
                    (status_mod.get("resultsFirstPostDateStruct") or {}).get("date")
                    or (status_mod.get("primaryCompletionDateStruct") or {}).get("date")
                    or (status_mod.get("completionDateStruct") or {}).get("date")
                    or ""
                ).strip()
                if (
                    len(results_date) >= 4
                    and results_date[:4].isdigit()
                    and int(results_date[:4]) < cutoff_year
                ):
                    continue
            elif status not in active_statuses:
                continue

            title = (
                str(ident.get("briefTitle") or ident.get("officialTitle") or "").strip()
                or f"Study {nct_id}"
            )

            arms_mod = protocol.get("armsInterventionsModule") or {}
            interventions: list[str] = []
            intervention_types: list[str] = []
            for item in arms_mod.get("interventions") or []:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if name and name not in interventions:
                    interventions.append(name)
                itype = str(item.get("type") or "").strip().upper()
                if itype and itype not in intervention_types:
                    intervention_types.append(itype)

            sponsor_mod = protocol.get("sponsorCollaboratorsModule") or {}
            lead_sponsor = sponsor_mod.get("leadSponsor") or {}
            sponsor = (
                str(lead_sponsor.get("name") or "").strip()
                if isinstance(lead_sponsor, dict)
                else ""
            )

            start_date = str((status_mod.get("startDateStruct") or {}).get("date") or "").strip()
            completion_date = str(
                (status_mod.get("primaryCompletionDateStruct") or {}).get("date")
                or (status_mod.get("completionDateStruct") or {}).get("date")
                or ""
            ).strip()

            enrollment_info = design_mod.get("enrollmentInfo") or {}
            raw_enrollment = (
                enrollment_info.get("count") if isinstance(enrollment_info, dict) else None
            )
            try:
                enrollment = int(raw_enrollment) if raw_enrollment is not None else None
            except (TypeError, ValueError):
                enrollment = None

            loc_mod = protocol.get("contactsLocationsModule") or {}
            countries: list[str] = []
            for loc in loc_mod.get("locations") or []:
                if not isinstance(loc, dict):
                    continue
                country = str(loc.get("country") or "").strip()
                if country and country not in countries:
                    countries.append(country)

            results.append(
                PipelineTrial(
                    nct_id=nct_id,
                    title=title,
                    phase=phase_label,
                    status=status,
                    interventions=interventions,
                    intervention_types=intervention_types,
                    sponsor=sponsor,
                    start_date=start_date,
                    completion_date=completion_date,
                    enrollment=enrollment,
                    has_results=has_results,
                    countries=countries,
                    url=f"https://clinicaltrials.gov/study/{nct_id}",
                )
            )

        results.sort(key=lambda t: t.start_date, reverse=True)
        results.sort(key=lambda t: phase_rank.get(t.phase, 99))
        return results[:limit]

    async def ping(self) -> bool:
        """Check live connectivity to ClinicalTrials.gov v2."""
        params = {"query.cond": "asthma", "pageSize": "1", "format": "json"}
        data = await self.http.get_json(
            CLINICAL_TRIALS_URL,
            params=params,
            rate_limiter=self.rate_limiter,
            use_cache=False,
        )
        return isinstance(data, dict) and "studies" in data
