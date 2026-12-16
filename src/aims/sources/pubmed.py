"""PubMed E-utilities async client and XML parser."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

from aims.models import Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text
from aims.study_types import classify_study_type

ESEARCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")


def _element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    return " ".join("".join(element.itertext()).split())


def _extract_year(article: ET.Element) -> int | None:
    pub_date = article.find(".//Journal/JournalIssue/PubDate")
    if pub_date is not None:
        year_el = pub_date.find("Year")
        if year_el is not None and year_el.text and year_el.text.strip().isdigit():
            return int(year_el.text.strip())
        medline_date = _element_text(pub_date.find("MedlineDate"))
        match = YEAR_RE.search(medline_date)
        if match:
            return int(match.group(0))

    article_date_year = article.find(".//ArticleDate/Year")
    if (
        article_date_year is not None
        and article_date_year.text
        and article_date_year.text.strip().isdigit()
    ):
        return int(article_date_year.text.strip())
    return None


def _extract_authors(article: ET.Element) -> list[str]:
    authors: list[str] = []
    for author in article.findall(".//AuthorList/Author"):
        last = _element_text(author.find("LastName"))
        initials = _element_text(author.find("Initials"))
        fore = _element_text(author.find("ForeName"))
        collective = _element_text(author.find("CollectiveName"))
        if last:
            suffix = initials or fore
            authors.append(f"{last} {suffix}".strip())
        elif collective:
            authors.append(collective)
    return authors


def _extract_abstract(article: ET.Element) -> str:
    parts: list[str] = []
    for node in article.findall(".//Abstract/AbstractText"):
        text = _element_text(node)
        if not text:
            continue
        label = (node.attrib.get("Label") or "").strip()
        if label and label.upper() != "UNLABELLED":
            parts.append(f"{label}: {text}")
        else:
            parts.append(text)
    return truncate_text(" ".join(parts), max_chars=1500)


def parse_pubmed_xml(xml_text: str) -> list[Source]:
    """Parse PubMed efetch XML into Source objects."""
    if not xml_text.strip():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SourceError(f"Failed to parse PubMed XML: {exc}") from exc

    sources: list[Source] = []
    for pubmed_article in root.findall(".//PubmedArticle"):
        pmid = _element_text(pubmed_article.find(".//MedlineCitation/PMID"))
        if not pmid:
            continue
        article = pubmed_article.find(".//MedlineCitation/Article")
        if article is None:
            continue
        title = _element_text(article.find("ArticleTitle")) or f"PubMed Article {pmid}"
        journal = (
            _element_text(article.find(".//Journal/Title"))
            or _element_text(article.find(".//Journal/ISOAbbreviation"))
            or None
        )
        year = _extract_year(article)
        authors = _extract_authors(article)
        snippet = _extract_abstract(article)
        pub_types = [
            _element_text(pt)
            for pt in article.findall(".//PublicationTypeList/PublicationType")
            if _element_text(pt)
        ]

        sources.append(
            Source(
                id=f"PMID:{pmid}",
                kind="pubmed",
                title=title.rstrip("."),
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                year=year,
                journal=journal,
                authors=authors,
                snippet=snippet,
                publication_types=pub_types,
                study_type=classify_study_type(pub_types),
            )
        )
    return sources


class PubMedClient:
    """Async client for NCBI PubMed E-utilities."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        api_key: str | None = None,
        email: str | None = None,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.api_key = (api_key or "").strip() or None
        self.email = (email or "").strip() or None
        rate = 10.0 if self.api_key else 3.0
        self.rate_limiter = rate_limiter or AsyncRateLimiter(rate)

    def _base_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {"tool": "aims"}
        if self.email:
            params["email"] = self.email
        if self.api_key:
            params["api_key"] = self.api_key
        return params

    async def search(self, query: str, *, retmax: int = 8) -> list[Source]:
        """Search PubMed and fetch full article metadata/abstracts."""
        search_params = {
            **self._base_params(),
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": str(retmax),
            "sort": "relevance",
        }
        data = await self.http.get_json(
            ESEARCH_URL,
            params=search_params,
            rate_limiter=self.rate_limiter,
        )
        id_list: list[str] = list((data or {}).get("esearchresult", {}).get("idlist", []))
        if not id_list:
            return []

        fetch_params = {
            **self._base_params(),
            "db": "pubmed",
            "id": ",".join(id_list),
            "retmode": "xml",
        }
        xml_text = await self.http.get_text(
            EFETCH_URL,
            params=fetch_params,
            rate_limiter=self.rate_limiter,
        )
        if not xml_text:
            return []
        return parse_pubmed_xml(xml_text)

    async def count_by_year(self, query: str, start_year: int, end_year: int) -> dict[int, int]:
        """Count indexed PubMed records per publication year (inclusive). Skips failing years."""
        clean = query.strip()
        if not clean or start_year > end_year:
            return {}
        counts: dict[int, int] = {}
        for year in range(start_year, end_year + 1):
            params = {
                **self._base_params(),
                "db": "pubmed",
                "term": f"({clean}) AND {year}[pdat]",
                "rettype": "count",
                "retmode": "json",
            }
            try:
                data = await self.http.get_json(
                    ESEARCH_URL,
                    params=params,
                    rate_limiter=self.rate_limiter,
                    allow_404=True,
                )
                if not isinstance(data, dict):
                    continue
                raw_count = (data.get("esearchresult") or {}).get("count")
                if raw_count is not None:
                    counts[year] = int(raw_count)
            except (SourceError, KeyError, TypeError, ValueError):
                continue
        return counts

    async def ping(self) -> bool:
        """Check live connectivity to NCBI E-utilities."""
        params = {
            **self._base_params(),
            "db": "pubmed",
            "term": "aspirin[Title]",
            "retmode": "json",
            "retmax": "1",
        }
        data = await self.http.get_json(
            ESEARCH_URL,
            params=params,
            rate_limiter=self.rate_limiter,
            use_cache=False,
        )
        return isinstance(data, dict) and "esearchresult" in data
