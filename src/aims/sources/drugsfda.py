"""openFDA Drugs@FDA async client for US FDA drug approvals."""

from __future__ import annotations

import re
from typing import Any

from aims.models import DrugApproval, Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text

OPENFDA_DRUGSFDA_URL = "https://api.fda.gov/drug/drugsfda.json"
DRUGSFDA_TIMEOUT = 30.0
_DIGITS_RE = re.compile(r"\d+")


def _format_fda_date(raw: Any) -> str:
    """Convert an openFDA YYYYMMDD date string to ISO YYYY-MM-DD."""
    s = str(raw or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return s
    return ""


def _describe_submission(sub: dict[str, Any]) -> str:
    sub_type = str(sub.get("submission_type") or "").strip().upper()
    desc = str(sub.get("submission_class_code_description") or "").strip()
    type_label = {
        "ORIG": "Original approval",
        "SUPPL": "Supplement",
    }.get(sub_type, sub_type.title() if sub_type else "Approval")
    if desc and desc.lower() != type_label.lower():
        return f"{type_label}: {desc}"
    return type_label


def _extract_digits(app_num: str) -> str:
    match = _DIGITS_RE.search(app_num)
    return match.group(0) if match else ""


def _parse_approval(record: dict[str, Any]) -> DrugApproval | None:
    app_num = str(record.get("application_number") or "").strip().upper()
    if not app_num:
        return None

    openfda = record.get("openfda") or {}
    products = record.get("products") or []
    first_prod = products[0] if products and isinstance(products[0], dict) else {}

    brand_names = openfda.get("brand_name") or []
    brand_name = (
        str(brand_names[0]).strip()
        if isinstance(brand_names, list) and brand_names
        else str(first_prod.get("brand_name") or "").strip()
    )

    generic_names = openfda.get("generic_name") or []
    generic_name = (
        str(generic_names[0]).strip() if isinstance(generic_names, list) and generic_names else ""
    )
    if not generic_name:
        ingredients = first_prod.get("active_ingredients") or []
        if isinstance(ingredients, list) and ingredients and isinstance(ingredients[0], dict):
            generic_name = str(ingredients[0].get("name") or "").strip()

    sponsor = str(record.get("sponsor_name") or "").strip()

    route = str(first_prod.get("route") or "").strip()
    if not route:
        routes = openfda.get("route") or []
        if isinstance(routes, list) and routes:
            route = str(routes[0]).strip()

    dosage_form = str(first_prod.get("dosage_form") or "").strip()
    if not dosage_form:
        forms = openfda.get("dosage_form") or []
        if isinstance(forms, list) and forms:
            dosage_form = str(forms[0]).strip()

    submissions = [s for s in (record.get("submissions") or []) if isinstance(s, dict)]
    orig_dates: list[str] = []
    approved_subs: list[tuple[str, dict[str, Any]]] = []
    for sub in submissions:
        status = str(sub.get("submission_status") or "").strip().upper()
        if status != "AP":
            continue
        iso_date = _format_fda_date(sub.get("submission_status_date"))
        if not iso_date:
            continue
        approved_subs.append((iso_date, sub))
        sub_type = str(sub.get("submission_type") or "").strip().upper()
        if sub_type == "ORIG":
            orig_dates.append(iso_date)

    approval_date = min(orig_dates) if orig_dates else ""
    latest_action_date = ""
    latest_action = ""
    if approved_subs:
        approved_subs.sort(key=lambda pair: pair[0], reverse=True)
        latest_action_date, latest_sub = approved_subs[0]
        latest_action = _describe_submission(latest_sub)

    digits = _extract_digits(app_num)
    url = (
        f"https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm"
        f"?event=overview.process&ApplNo={digits}"
        if digits
        else "https://www.accessdata.fda.gov/scripts/cder/daf/"
    )

    return DrugApproval(
        application_number=app_num,
        brand_name=brand_name,
        generic_name=generic_name,
        sponsor=sponsor,
        approval_date=approval_date,
        latest_action_date=latest_action_date,
        latest_action=latest_action,
        route=route,
        dosage_form=dosage_form,
        url=url,
    )


def to_source(approval: DrugApproval) -> Source:
    """Convert a DrugApproval into a unified Source record."""
    label = approval.brand_name or approval.generic_name or approval.application_number
    parts: list[str] = [f"FDA application {approval.application_number}"]
    if approval.generic_name and approval.generic_name.lower() != label.lower():
        parts.append(f"Generic: {approval.generic_name}")
    if approval.sponsor:
        parts.append(f"Sponsor: {approval.sponsor}")
    if approval.approval_date:
        parts.append(f"Original approval: {approval.approval_date}")
    if approval.latest_action and approval.latest_action_date:
        parts.append(f"Latest action ({approval.latest_action_date}): {approval.latest_action}")
    if approval.dosage_form or approval.route:
        form_route = " / ".join(p for p in (approval.dosage_form, approval.route) if p)
        parts.append(f"Form/Route: {form_route}")

    year: int | None = None
    if len(approval.approval_date) >= 4 and approval.approval_date[:4].isdigit():
        year = int(approval.approval_date[:4])

    return Source(
        id=f"FDA-APP:{approval.application_number}",
        kind="drugsfda",
        title=f"{label} ({approval.application_number}) — FDA Drugs@FDA",
        url=approval.url,
        year=year,
        snippet=truncate_text(". ".join(parts) + ".", max_chars=1500),
        publication_types=["FDA Drug Approval"],
    )


class DrugsFDAClient:
    """Async client for the openFDA Drugs@FDA endpoint."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(3.0)

    async def _query_name(self, name: str, *, fetch_limit: int) -> list[dict[str, Any]]:
        clean = name.replace('"', "").strip()
        if not clean:
            return []

        # Some records carry no ``openfda`` block (e.g. semaglutide), so fall back to product fields.
        for field in (
            "openfda.generic_name",
            "openfda.brand_name",
            "products.active_ingredients.name",
            "products.brand_name",
        ):
            params = {
                "search": f'{field}:"{clean}"',
                "limit": str(fetch_limit),
            }
            data = await self.http.get_json(
                OPENFDA_DRUGSFDA_URL,
                params=params,
                rate_limiter=self.rate_limiter,
                allow_404=True,
                timeout=DRUGSFDA_TIMEOUT,
            )
            if isinstance(data, dict):
                results = data.get("results") or []
                if isinstance(results, list) and results:
                    return [r for r in results if isinstance(r, dict)]
        return []

    async def approvals_for(
        self,
        names: list[str],
        *,
        limit_per_name: int = 2,
        max_names: int = 12,
    ) -> list[DrugApproval]:
        """Look up FDA drug approvals for a list of generic or brand drug names."""
        if not names or limit_per_name <= 0 or max_names <= 0:
            return []

        cleaned_names: list[str] = []
        seen_names: set[str] = set()
        for raw in names:
            clean = str(raw or "").replace('"', "").strip()
            key = clean.lower()
            if clean and key not in seen_names:
                seen_names.add(key)
                cleaned_names.append(clean)
            if len(cleaned_names) >= max_names:
                break

        by_app: dict[str, DrugApproval] = {}
        fetch_limit = max(10, limit_per_name * 5)

        for name in cleaned_names:
            records = await self._query_name(name, fetch_limit=fetch_limit)
            if not records:
                continue
            try:
                parsed = [
                    approval for rec in records if (approval := _parse_approval(rec)) is not None
                ]
            except (KeyError, TypeError, ValueError) as exc:
                raise SourceError(f"Failed to parse Drugs@FDA response for {name}: {exc}") from exc

            has_originator = any(a.application_number.startswith(("NDA", "BLA")) for a in parsed)
            if has_originator:
                parsed = [a for a in parsed if not a.application_number.startswith("ANDA")]

            parsed.sort(
                key=lambda a: (a.approval_date or "", a.latest_action_date or ""),
                reverse=True,
            )
            for approval in parsed[:limit_per_name]:
                if approval.application_number not in by_app:
                    by_app[approval.application_number] = approval

        approvals = list(by_app.values())
        # Generic (ANDA) copies add noise once any originator (NDA/BLA) record is present.
        if any(a.application_number.startswith(("NDA", "BLA")) for a in approvals):
            approvals = [a for a in approvals if not a.application_number.startswith("ANDA")]
        approvals.sort(
            key=lambda a: (a.approval_date or "", a.latest_action_date or ""),
            reverse=True,
        )
        return approvals
