"""OpenAlex REST API async client for PMID citation counts."""

from __future__ import annotations

import re

from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError

OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_TIMEOUT = 25.0
_PMID_DIGITS_RE = re.compile(r"(\d+)$")


def _bare_pmid(raw: str) -> str:
    s = str(raw or "").strip()
    if s.upper().startswith("PMID:"):
        s = s[5:].strip()
    match = _PMID_DIGITS_RE.search(s)
    return match.group(1) if match else ""


class OpenAlexClient:
    """Async client for fetching citation counts from OpenAlex by PMID."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(5.0)

    async def citation_counts(self, pmids: list[str]) -> dict[str, int]:
        """Return {bare_pmid: cited_by_count} for the given PMIDs in batches of 50."""
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in pmids or []:
            bare = _bare_pmid(raw)
            if bare and bare not in seen:
                seen.add(bare)
                cleaned.append(bare)

        if not cleaned:
            return {}

        counts: dict[str, int] = {}
        batch_size = 50
        for idx in range(0, len(cleaned), batch_size):
            batch = cleaned[idx : idx + batch_size]
            params = {
                "filter": f"pmid:{'|'.join(batch)}",
                "select": "ids,cited_by_count",
                "per-page": str(batch_size),
            }
            try:
                data = await self.http.get_json(
                    OPENALEX_WORKS_URL,
                    params=params,
                    rate_limiter=self.rate_limiter,
                    allow_404=True,
                    timeout=OPENALEX_TIMEOUT,
                )
                if not isinstance(data, dict):
                    continue
                for work in data.get("results") or []:
                    if not isinstance(work, dict):
                        continue
                    ids = work.get("ids") or {}
                    raw_pmid = ids.get("pmid") if isinstance(ids, dict) else ""
                    bare = _bare_pmid(str(raw_pmid or ""))
                    cited = work.get("cited_by_count")
                    if bare and cited is not None:
                        counts[bare] = int(cited)
            except (SourceError, KeyError, TypeError, ValueError):
                continue

        return counts
