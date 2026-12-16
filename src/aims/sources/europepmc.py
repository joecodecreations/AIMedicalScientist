"""Europe PMC REST API async client for citation-ranked literature and preprints."""

from __future__ import annotations

import html
import re
from typing import Any

from aims.models import Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text
from aims.study_types import classify_study_type

EUROPEPMC_SEARCH_URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
EUROPEPMC_TIMEOUT = 45.0
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_tags(raw: Any) -> str:
    if not raw:
        return ""
    text = _HTML_TAG_RE.sub(" ", str(raw))
    text = html.unescape(text)
    return " ".join(text.split())


def _parse_authors(author_string: Any) -> list[str]:
    if not author_string:
        return []
    raw = str(author_string).strip().rstrip(".")
    if not raw:
        return []
    return [part.strip().rstrip(".") for part in raw.split(",") if part.strip().rstrip(".")]


def _parse_int(value: Any) -> int | None:
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


class EuropePMCClient:
    """Async client for the Europe PMC REST search API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(5.0)

    async def search(
        self,
        query: str,
        *,
        limit: int = 8,
        sort: str = "CITED desc",
        preprints_only: bool = False,
    ) -> list[Source]:
        """Search Europe PMC articles or preprints and return Source records."""
        clean = query.strip()
        if not clean or limit <= 0:
            return []

        effective_query = f"({clean}) AND SRC:PPR" if preprints_only else clean
        effective_sort = "P_PDATE_D desc" if preprints_only else sort

        params = {
            "query": effective_query,
            "format": "json",
            "resultType": "core",
            "pageSize": str(limit),
            "sort": effective_sort,
        }
        data = await self.http.get_json(
            EUROPEPMC_SEARCH_URL,
            params=params,
            rate_limiter=self.rate_limiter,
            allow_404=True,
            timeout=EUROPEPMC_TIMEOUT,
        )
        if not isinstance(data, dict):
            return []
        try:
            results = (data.get("resultList") or {}).get("result") or []
            sources: list[Source] = []
            for item in results:
                if not isinstance(item, dict):
                    continue
                src_code = str(item.get("source") or "MED").strip()
                pmid = str(item.get("pmid") or "").strip()
                rec_id = str(item.get("id") or pmid).strip()
                if not rec_id:
                    continue

                source_id = f"PMID:{pmid}" if pmid else f"EPMC:{src_code}:{rec_id}"
                title = _strip_tags(item.get("title")).rstrip(".") or f"Europe PMC {rec_id}"
                authors = _parse_authors(item.get("authorString"))
                journal = str(item.get("journalTitle") or "").strip() or None
                year = _parse_int(item.get("pubYear"))
                abstract = truncate_text(_strip_tags(item.get("abstractText")), max_chars=1500)
                cited_by = _parse_int(item.get("citedByCount"))
                open_access = str(item.get("isOpenAccess") or "").strip().upper() == "Y"
                is_preprint = src_code.upper() == "PPR"
                url = f"https://europepmc.org/article/{src_code}/{rec_id}"

                pub_types: list[str] = []
                pub_type_list = (item.get("pubTypeList") or {}).get("pubType") or []
                if isinstance(pub_type_list, list):
                    pub_types = [str(pt).strip() for pt in pub_type_list if str(pt).strip()]
                if is_preprint and "Preprint" not in pub_types:
                    pub_types.append("Preprint")

                sources.append(
                    Source(
                        id=source_id,
                        kind="europepmc",
                        title=title,
                        url=url,
                        year=year,
                        journal=journal,
                        authors=authors,
                        snippet=abstract,
                        publication_types=pub_types,
                        cited_by=cited_by,
                        is_preprint=is_preprint,
                        open_access=open_access,
                        study_type=classify_study_type(pub_types, is_preprint=is_preprint),
                    )
                )
            return sources
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceError(f"Failed to parse Europe PMC response: {exc}") from exc
