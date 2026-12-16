"""openFDA drug label async client."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aims.models import Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, truncate_text

OPENFDA_LABEL_URL = "https://api.fda.gov/drug/label.json"

FDA_FIELDS: tuple[str, ...] = (
    "indications_and_usage",
    "dosage_and_administration",
    "boxed_warning",
    "warnings",
    "warnings_and_cautions",
    "contraindications",
    "drug_interactions",
    "adverse_reactions",
    "overdosage",
    "mechanism_of_action",
    "clinical_pharmacology",
)

FIELD_TITLES: dict[str, str] = {
    "indications_and_usage": "Indications & Usage",
    "dosage_and_administration": "Dosage & Administration",
    "boxed_warning": "Boxed Warning",
    "warnings": "Warnings",
    "warnings_and_cautions": "Warnings & Cautions",
    "contraindications": "Contraindications",
    "drug_interactions": "Drug Interactions",
    "adverse_reactions": "Adverse Reactions",
    "overdosage": "Overdosage",
    "mechanism_of_action": "Mechanism of Action",
    "clinical_pharmacology": "Clinical Pharmacology",
}


def _join_field(result: dict[str, Any], key: str) -> str:
    value = result.get(key)
    if isinstance(value, list):
        return " ".join(str(item) for item in value if item).strip()
    if isinstance(value, str):
        return value.strip()
    return ""


@dataclass(slots=True)
class FDALabel:
    """Parsed subset of an openFDA drug product label."""

    set_id: str
    brand_name: str | None = None
    generic_name: str | None = None
    effective_year: int | None = None
    sections: dict[str, str] = field(default_factory=dict)

    @property
    def display_name(self) -> str:
        if self.generic_name and self.brand_name:
            if self.generic_name.lower() == self.brand_name.lower():
                return self.brand_name
            return f"{self.generic_name} ({self.brand_name})"
        return self.generic_name or self.brand_name or "FDA Drug Label"

    @property
    def url(self) -> str:
        return f"https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={self.set_id}"

    def source_for_fields(
        self, fields: tuple[str, ...], *, suffix: str | None = None
    ) -> Source | None:
        """Build a Source combining requested FDA label fields."""
        parts: list[str] = []
        included_labels: list[str] = []
        for field_name in fields:
            text = self.sections.get(field_name, "")
            if text:
                label = FIELD_TITLES.get(field_name, field_name.replace("_", " ").title())
                included_labels.append(label)
                parts.append(f"{label}: {text}")
        if not parts:
            return None
        source_id = f"FDA:{self.set_id}" if not suffix else f"FDA:{self.set_id}:{suffix}"
        title_suffix = ", ".join(included_labels)
        return Source(
            id=source_id,
            kind="openfda",
            title=f"FDA Label ({self.display_name}) — {title_suffix}",
            url=self.url,
            year=self.effective_year,
            journal="U.S. Food & Drug Administration / DailyMed",
            snippet=truncate_text(" ".join(parts), max_chars=1500),
            publication_types=["FDA Prescribing Information"],
        )


def parse_fda_label(data: dict[str, Any]) -> FDALabel | None:
    """Parse openFDA drug label response JSON into an FDALabel."""
    results = data.get("results") or []
    if not results:
        return None
    record = results[0]
    set_id = str(record.get("set_id") or record.get("id") or "unknown").strip()
    openfda = record.get("openfda") or {}
    brand_names = openfda.get("brand_name") or []
    generic_names = openfda.get("generic_name") or []
    effective_time = str(record.get("effective_time") or "")
    effective_year = (
        int(effective_time[:4])
        if len(effective_time) >= 4 and effective_time[:4].isdigit()
        else None
    )

    sections: dict[str, str] = {}
    for field_name in FDA_FIELDS:
        text = _join_field(record, field_name)
        if text:
            sections[field_name] = text

    return FDALabel(
        set_id=set_id,
        brand_name=str(brand_names[0]) if brand_names else None,
        generic_name=str(generic_names[0]) if generic_names else None,
        effective_year=effective_year,
        sections=sections,
    )


class OpenFDAClient:
    """Async client for the openFDA Drug Labeling API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(3.0)

    async def fetch_label(self, name: str) -> FDALabel | None:
        """Fetch an FDA drug label by generic or brand name. Returns None on 404."""
        clean = name.replace('"', "").strip()
        if not clean:
            return None
        search_expr = f'openfda.generic_name:"{clean}" openfda.brand_name:"{clean}"'
        data = await self.http.get_json(
            OPENFDA_LABEL_URL,
            params={"search": search_expr, "limit": "1"},
            rate_limiter=self.rate_limiter,
            allow_404=True,
        )
        if not isinstance(data, dict):
            return None
        return parse_fda_label(data)

    async def ping(self) -> bool:
        """Check live connectivity to openFDA."""
        data = await self.http.get_json(
            OPENFDA_LABEL_URL,
            params={"search": 'openfda.generic_name:"metformin"', "limit": "1"},
            rate_limiter=self.rate_limiter,
            allow_404=True,
            use_cache=False,
        )
        return isinstance(data, dict) and bool(data.get("results"))
