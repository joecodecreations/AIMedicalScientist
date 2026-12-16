"""openFDA FAERS spontaneous adverse-event reporting async client."""

from __future__ import annotations

from aims.models import AdverseEventCount
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError

OPENFDA_EVENT_URL = "https://api.fda.gov/drug/event.json"


class FAERSClient:
    """Async client for the openFDA Drug Adverse Event (FAERS) API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(3.0)

    async def top_reactions(self, drug: str, limit: int = 15) -> list[AdverseEventCount]:
        """Return top reported MedDRA reaction terms for a generic drug name (404 -> [])."""
        clean = drug.replace('"', "").strip()
        if not clean or limit <= 0:
            return []
        params = {
            "search": f'patient.drug.openfda.generic_name:"{clean}"',
            "count": "patient.reaction.reactionmeddrapt.exact",
            "limit": str(limit),
        }
        try:
            data = await self.http.get_json(
                OPENFDA_EVENT_URL,
                params=params,
                rate_limiter=self.rate_limiter,
                allow_404=True,
            )
            if not isinstance(data, dict):
                return []
            results = data.get("results") or []
            counts: list[AdverseEventCount] = []
            for item in results:
                if not isinstance(item, dict):
                    continue
                term = str(item.get("term") or "").strip()
                raw_count = item.get("count")
                if not term or raw_count is None:
                    continue
                counts.append(AdverseEventCount(term=term, count=int(raw_count)))
            return counts
        except (SourceError, KeyError, TypeError, ValueError):
            return []

    async def total_reports(self, drug: str) -> int | None:
        """Return total number of FAERS reports mentioning a generic drug name (404 -> None)."""
        clean = drug.replace('"', "").strip()
        if not clean:
            return None
        params = {
            "search": f'patient.drug.openfda.generic_name:"{clean}"',
            "limit": "1",
        }
        try:
            data = await self.http.get_json(
                OPENFDA_EVENT_URL,
                params=params,
                rate_limiter=self.rate_limiter,
                allow_404=True,
            )
            if not isinstance(data, dict):
                return None
            total = ((data.get("meta") or {}).get("results") or {}).get("total")
            if total is None:
                return None
            return int(total)
        except (SourceError, KeyError, TypeError, ValueError):
            return None
