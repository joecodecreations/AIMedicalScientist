"""NIH RePORTER v2 async client for NIH-funded biomedical research projects."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from aims.models import FundedProject, Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text

NIH_REPORTER_SEARCH_URL = "https://api.reporter.nih.gov/v2/projects/search"
NIH_REPORTER_TIMEOUT = 30.0


def _iso_date(raw: Any) -> str:
    s = str(raw or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    return ""


def _normalize_title(raw: Any) -> str:
    title = " ".join(str(raw or "").split())
    if title and title.isupper():
        return title.title()
    return title


def _parse_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _parse_project(item: dict[str, Any]) -> FundedProject | None:
    project_num = str(item.get("project_num") or "").strip()
    if not project_num:
        return None

    title = _normalize_title(item.get("project_title")) or project_num
    org = item.get("organization") or {}
    organization = str(org.get("org_name") or "").strip() if isinstance(org, dict) else ""

    pis: list[str] = []
    for pi in item.get("principal_investigators") or []:
        if not isinstance(pi, dict):
            continue
        full_name = str(pi.get("full_name") or "").strip()
        if full_name and full_name not in pis:
            pis.append(full_name)

    fiscal_year = _parse_int(item.get("fiscal_year"))
    award_amount = _parse_int(item.get("award_amount"))

    ic_admin = item.get("agency_ic_admin") or {}
    institute = (
        str(ic_admin.get("abbreviation") or "").strip() if isinstance(ic_admin, dict) else ""
    )

    start_date = _iso_date(item.get("project_start_date"))
    end_date = _iso_date(item.get("project_end_date"))
    summary = truncate_text(str(item.get("abstract_text") or ""), max_chars=400)

    appl_id = str(item.get("appl_id") or "").strip()
    url = f"https://reporter.nih.gov/project-details/{appl_id}" if appl_id else ""

    return FundedProject(
        project_num=project_num,
        title=title,
        organization=organization,
        principal_investigators=pis,
        fiscal_year=fiscal_year,
        award_amount=award_amount,
        institute=institute,
        start_date=start_date,
        end_date=end_date,
        summary=summary,
        url=url,
    )


def _title_phrase(topic: str) -> str:
    """Exact-phrase query: the broad `terms` field pulled in large unrelated grants."""
    return '"' + topic.replace('"', " ").strip() + '"'


def to_source(project: FundedProject) -> Source:
    """Convert a FundedProject into a unified Source record."""
    parts: list[str] = []
    if project.institute:
        parts.append(f"NIH {project.institute}")
    if project.organization:
        parts.append(project.organization)
    if project.fiscal_year is not None:
        parts.append(f"FY{project.fiscal_year}")
    if project.award_amount is not None:
        parts.append(f"Award: ${project.award_amount:,}")
    if project.summary:
        parts.append(project.summary)

    return Source(
        id=f"NIH:{project.project_num}",
        kind="nih_reporter",
        title=project.title,
        url=project.url or "https://reporter.nih.gov/",
        year=project.fiscal_year,
        authors=project.principal_investigators,
        snippet=truncate_text(" | ".join(parts), max_chars=1500),
        publication_types=["NIH Funded Project"],
    )


class NIHReporterClient:
    """Async client for the NIH RePORTER v2 projects search API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(3.0)

    async def search(self, topic: str, *, limit: int = 10) -> list[FundedProject]:
        """Search active/recent NIH-funded projects matching topic, sorted by award amount."""
        clean = topic.strip()
        if not clean or limit <= 0:
            return []

        current_fy = datetime.now(UTC).year
        fiscal_years = [current_fy, current_fy - 1, current_fy - 2]

        payload = {
            "criteria": {
                "advanced_text_search": {
                    "operator": "advanced",
                    "search_field": "projecttitle",
                    "search_text": _title_phrase(clean),
                },
                "fiscal_years": fiscal_years,
            },
            "offset": 0,
            "limit": min(limit * 3, 50),
            "sort_field": "award_amount",
            "sort_order": "desc",
        }

        data = await self.http.post_json(
            NIH_REPORTER_SEARCH_URL,
            json=payload,
            rate_limiter=self.rate_limiter,
            allow_404=True,
            timeout=NIH_REPORTER_TIMEOUT,
        )
        if not isinstance(data, dict):
            return []

        try:
            results = data.get("results") or []
            projects: list[FundedProject] = []
            seen_titles: set[str] = set()
            for item in results:
                if not isinstance(item, dict):
                    continue
                proj = _parse_project(item)
                if proj is None:
                    continue
                # One row per project: the same grant appears once per fiscal year.
                key = proj.title.casefold()
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                projects.append(proj)
            return projects[:limit]
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"Failed to parse NIH RePORTER response: {exc}") from exc

    async def funding_by_year(self, topic: str, *, years: int = 10) -> dict[int, int]:
        """Sum NIH award dollars per fiscal year for the given topic (up to 500 projects/year)."""
        clean = topic.strip()
        if not clean or years <= 0:
            return {}

        current_fy = datetime.now(UTC).year
        target_years = list(range(current_fy - years + 1, current_fy + 1))
        sem = asyncio.Semaphore(3)

        async def _fetch_year(fy: int) -> tuple[int, int] | None:
            payload = {
                "criteria": {
                    "advanced_text_search": {
                        "operator": "advanced",
                        "search_field": "projecttitle",
                        "search_text": _title_phrase(clean),
                    },
                    "fiscal_years": [fy],
                },
                "include_fields": ["AwardAmount", "FiscalYear"],
                "offset": 0,
                "limit": 500,
            }
            async with sem:
                try:
                    data = await self.http.post_json(
                        NIH_REPORTER_SEARCH_URL,
                        json=payload,
                        rate_limiter=self.rate_limiter,
                        allow_404=True,
                        timeout=NIH_REPORTER_TIMEOUT,
                    )
                except SourceError:
                    return None
            if not isinstance(data, dict):
                return None
            results = data.get("results") or []
            total = 0
            for item in results:
                if not isinstance(item, dict):
                    continue
                amt = _parse_int(item.get("award_amount"))
                if amt is not None and amt > 0:
                    total += amt
            return fy, total

        gathered = await asyncio.gather(*(_fetch_year(fy) for fy in target_years))
        totals: dict[int, int] = {}
        for pair in gathered:
            if pair is not None:
                fy, total = pair
                totals[fy] = total
        return dict(sorted(totals.items()))
