"""MedlinePlus (NLM) Health Topics XML web service async client."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

from aims.models import PatientResource, Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text

MEDLINEPLUS_SEARCH_URL = "https://wsearch.nlm.nih.gov/ws/query"
MEDLINEPLUS_TIMEOUT = 25.0
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SLUG_BAD_RE = re.compile(r"[^a-z0-9-]+")


def _clean_html(raw: str) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    stripped = _HTML_TAG_RE.sub(" ", unescaped)
    return " ".join(html.unescape(stripped).split())


def _url_slug(url: str) -> str:
    path = urlparse(url).path.strip("/")
    segment = path.split("/")[-1] if path else ""
    if segment.lower().endswith(".html"):
        segment = segment[:-5]
    elif segment.lower().endswith(".htm"):
        segment = segment[:-4]
    slug = _SLUG_BAD_RE.sub("-", segment.lower()).strip("-")
    return slug or "topic"


def to_source(resource: PatientResource) -> Source:
    """Convert a PatientResource into a unified Source record."""
    slug = _url_slug(resource.url)
    snippet = resource.summary or f"Plain-language patient guide from {resource.organization}."
    return Source(
        id=f"MEDLINEPLUS:{slug}",
        kind="medlineplus",
        title=resource.title,
        url=resource.url,
        snippet=truncate_text(snippet, max_chars=1500),
        publication_types=["Patient Education"],
    )


class MedlinePlusClient:
    """Async client for the NLM MedlinePlus Health Topics web service."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(3.0)

    async def search(self, topic: str, *, limit: int = 3) -> list[PatientResource]:
        """Search MedlinePlus health topics and return plain-language PatientResource records."""
        clean = topic.strip()
        if not clean or limit <= 0:
            return []

        params = {
            "db": "healthTopics",
            "term": clean,
            "retmax": str(limit),
        }
        xml_text = await self.http.get_text(
            MEDLINEPLUS_SEARCH_URL,
            params=params,
            rate_limiter=self.rate_limiter,
            allow_404=True,
            timeout=MEDLINEPLUS_TIMEOUT,
        )
        if not xml_text or not xml_text.strip():
            return []

        upper_xml = xml_text.upper()
        if "<!DOCTYPE" in upper_xml or "<!ENTITY" in upper_xml:
            raise SourceError("Rejected MedlinePlus XML containing DOCTYPE or ENTITY declaration")

        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise SourceError(f"Failed to parse MedlinePlus XML: {exc}") from exc

        resources: list[PatientResource] = []
        for doc in root.findall(".//document"):
            url = str(doc.attrib.get("url") or "").strip()
            if not url:
                continue

            title = ""
            summary = ""
            org = ""
            for content in doc.findall("content"):
                name = str(content.attrib.get("name") or "").strip()
                raw_text = "".join(content.itertext())
                if name == "title" and not title:
                    title = _clean_html(raw_text)
                elif name == "FullSummary" and not summary:
                    summary = truncate_text(_clean_html(raw_text), max_chars=900)
                elif name == "organizationName" and not org:
                    org = _clean_html(raw_text)

            if not title:
                continue
            resources.append(
                PatientResource(
                    title=title,
                    summary=summary,
                    url=url,
                    organization=org or "MedlinePlus",
                )
            )
            if len(resources) >= limit:
                break

        return resources
