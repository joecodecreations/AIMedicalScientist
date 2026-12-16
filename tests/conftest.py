"""Shared pytest fixtures and offline httpx.MockTransport for AIMS tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from aims.config import Settings
from aims.sources.base import AsyncRateLimiter

FIXTURES_DIR = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).parent.parent


def load_fixture_text(name: str) -> str:
    """Read a text/XML fixture file from tests/fixtures/."""
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def load_fixture_json(name: str) -> Any:
    """Read and parse a JSON fixture file from tests/fixtures/."""
    return json.loads(load_fixture_text(name))


class RecordingMockTransport(httpx.MockTransport):
    """httpx.MockTransport that records every incoming request."""

    def __init__(
        self,
        handler: Callable[[httpx.Request], httpx.Response],
    ) -> None:
        self.calls: list[httpx.Request] = []

        def _wrapped(request: httpx.Request) -> httpx.Response:
            self.calls.append(request)
            return handler(request)

        super().__init__(_wrapped)


def make_mock_transport(
    *,
    status_overrides: dict[str, int] | None = None,
    custom_handler: Callable[[httpx.Request], httpx.Response | None] | None = None,
) -> RecordingMockTransport:
    """Create an offline MockTransport routing biomedical API endpoints to fixtures.

    Args:
        status_overrides: Optional mapping of hostname (e.g. ``"clinicaltrials.gov"``)
            to an HTTP status code to return instead of the fixture payload.
        custom_handler: Optional callback inspected first; return an ``httpx.Response``
            to override default routing or ``None`` to fall through.
    """
    overrides = status_overrides or {}
    pubmed_esearch = load_fixture_json("pubmed_esearch.json")
    pubmed_efetch = load_fixture_text("pubmed_efetch.xml")
    clinicaltrials = load_fixture_json("clinicaltrials.json")
    openfda_label = load_fixture_json("openfda_label.json")
    pubchem_props = load_fixture_json("pubchem_properties.json")
    pubchem_desc = load_fixture_json("pubchem_description.json")
    wiki_summary = load_fixture_json("wikipedia_summary.json")
    wiki_search = load_fixture_json("wikipedia_search.json")
    wiki_media = load_fixture_json("wikipedia_media_list.json")
    commons_info = load_fixture_json("commons_imageinfo.json")
    ot_search_disease = load_fixture_json("opentargets_search_disease.json")
    ot_search_drug = load_fixture_json("opentargets_search_drug.json")
    ot_disease_targets = load_fixture_json("opentargets_disease_targets.json")
    ot_disease_drugs = load_fixture_json("opentargets_disease_drugs.json")
    ot_drug_profile = load_fixture_json("opentargets_drug_profile.json")
    epmc_search = load_fixture_json("europepmc_search.json")
    epmc_preprints = load_fixture_json("europepmc_preprints.json")
    faers_reactions = load_fixture_json("faers_reactions.json")
    faers_total = load_fixture_json("faers_total.json")

    fake_jpeg_bytes = (
        b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
    )
    fake_png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"

    def _handler(request: httpx.Request) -> httpx.Response:
        if custom_handler is not None:
            custom = custom_handler(request)
            if custom is not None:
                return custom

        host = request.url.host
        path = request.url.path

        if host in overrides:
            code = overrides[host]
            return httpx.Response(code, json={"error": f"Simulated HTTP {code}"})

        if host == "eutils.ncbi.nlm.nih.gov":
            if path.endswith("/esearch.fcgi"):
                return httpx.Response(200, json=pubmed_esearch)
            if path.endswith("/efetch.fcgi"):
                return httpx.Response(
                    200,
                    text=pubmed_efetch,
                    headers={"Content-Type": "application/xml"},
                )

        if host == "clinicaltrials.gov" and path == "/api/v2/studies":
            return httpx.Response(200, json=clinicaltrials)

        if host == "api.fda.gov" and path == "/drug/label.json":
            return httpx.Response(200, json=openfda_label)

        if host == "api.fda.gov" and path == "/drug/event.json":
            if "count" in request.url.params:
                return httpx.Response(200, json=faers_reactions)
            return httpx.Response(200, json=faers_total)

        if host == "api.fda.gov" and path == "/drug/drugsfda.json":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "application_number": "NDA208065",
                            "sponsor_name": "ASTRAZENECA",
                            "openfda": {
                                "brand_name": ["TAGRISSO"],
                                "generic_name": ["OSIMERTINIB MESYLATE"],
                                "route": ["ORAL"],
                                "dosage_form": ["TABLET"],
                            },
                            "submissions": [
                                {
                                    "submission_type": "ORIG",
                                    "submission_status": "AP",
                                    "submission_status_date": "20151113",
                                    "submission_class_code_description": "Type 1 - New Molecular Entity",
                                },
                                {
                                    "submission_type": "SUPPL",
                                    "submission_status": "AP",
                                    "submission_status_date": "20201218",
                                    "submission_class_code_description": "Efficacy",
                                },
                            ],
                        }
                    ]
                },
            )

        if host == "api.reporter.nih.gov" and path == "/v2/projects/search":
            try:
                body = json.loads(request.content.decode("utf-8"))
            except ValueError:
                body = {}
            fys = (body.get("criteria") or {}).get("fiscal_years") or [2025]
            fy = int(fys[0]) if fys else 2025
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "appl_id": 10987654,
                            "project_num": f"R01CA123456-{fy % 100:02d}",
                            "project_title": "Targeted Therapy Resistance Mechanisms",
                            "organization": {"org_name": "Example Cancer Center"},
                            "principal_investigators": [{"full_name": "Jane Doe"}],
                            "fiscal_year": fy,
                            "award_amount": 1_500_000,
                            "agency_ic_admin": {"abbreviation": "NCI"},
                            "project_start_date": "2023-07-01T00:00:00Z",
                            "project_end_date": "2027-06-30T00:00:00Z",
                            "abstract_text": "Investigating resistance pathways in targeted therapy.",
                        }
                    ]
                },
            )

        if host == "wsearch.nlm.nih.gov" and path == "/ws/query":
            xml_body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                "<nlmSearchResult><list>"
                '<document url="https://medlineplus.gov/lungcancer.html">'
                '<content name="title">Lung Cancer</content>'
                '<content name="FullSummary">Plain-language overview of lung cancer.</content>'
                '<content name="organizationName">National Cancer Institute</content>'
                "</document>"
                "</list></nlmSearchResult>"
            )
            return httpx.Response(
                200,
                text=xml_body,
                headers={"Content-Type": "application/xml"},
            )

        if host == "api.openalex.org" and path == "/works":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/38000001"},
                            "cited_by_count": 42,
                        },
                        {
                            "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/37000002"},
                            "cited_by_count": 17,
                        },
                    ]
                },
            )

        if host == "pubchem.ncbi.nlm.nih.gov":
            if path.startswith("/rest/pug/compound/name/"):
                if "/property/" in path:
                    return httpx.Response(200, json=pubchem_props)
                if path.endswith("/description/JSON"):
                    return httpx.Response(200, json=pubchem_desc)
            if path.startswith("/rest/pug/compound/cid/") and path.endswith("/PNG"):
                return httpx.Response(
                    200,
                    content=fake_png_bytes,
                    headers={"Content-Type": "image/png"},
                )

        if host == "en.wikipedia.org":
            if path.startswith("/api/rest_v1/page/summary/"):
                return httpx.Response(200, json=wiki_summary)
            if path.startswith("/api/rest_v1/page/media-list/"):
                return httpx.Response(200, json=wiki_media)
            if path == "/w/api.php":
                return httpx.Response(200, json=wiki_search)

        if host == "commons.wikimedia.org" and path == "/w/api.php":
            return httpx.Response(200, json=commons_info)

        if host == "upload.wikimedia.org":
            if path.endswith(".png"):
                return httpx.Response(
                    200,
                    content=fake_png_bytes,
                    headers={"Content-Type": "image/png"},
                )
            return httpx.Response(
                200,
                content=fake_jpeg_bytes,
                headers={"Content-Type": "image/jpeg"},
            )

        if host == "api.platform.opentargets.org" and path == "/api/v4/graphql":
            try:
                body = json.loads(request.content.decode("utf-8"))
            except ValueError:
                return httpx.Response(400, json={"error": "Invalid JSON"})
            query_text = str(body.get("query") or "")
            variables = body.get("variables") or {}
            if "search(" in query_text:
                entities = variables.get("e") or []
                if "drug" in entities:
                    return httpx.Response(200, json=ot_search_drug)
                return httpx.Response(200, json=ot_search_disease)
            if "associatedTargets" in query_text:
                return httpx.Response(200, json=ot_disease_targets)
            if "drugAndClinicalCandidates" in query_text or "knownDrugs" in query_text:
                return httpx.Response(200, json=ot_disease_drugs)
            if "drug(chemblId:" in query_text:
                return httpx.Response(200, json=ot_drug_profile)

        if host == "www.ebi.ac.uk" and path == "/europepmc/webservices/rest/search":
            q = request.url.params.get("query", "")
            if "SRC:PPR" in q:
                return httpx.Response(200, json=epmc_preprints)
            return httpx.Response(200, json=epmc_search)

        return httpx.Response(404, json={"error": f"Unmocked endpoint: {request.url}"})

    return RecordingMockTransport(_handler)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """Build a Settings instance isolated to tmp_path with no .env side effects."""
    defaults: dict[str, Any] = {
        "provider": "none",
        "model": None,
        "anthropic_api_key": None,
        "anthropic_auth_token": None,
        "openai_api_key": None,
        "ncbi_api_key": None,
        "ncbi_email": None,
        "data_dir": tmp_path / "data",
        "cache_dir": tmp_path / "cache",
        "cache_ttl_days": 7,
        "concurrency": 4,
        "max_sources": 4,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


@pytest.fixture(autouse=True)
def _instant_rate_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep AsyncRateLimiter non-blocking in unit tests so the suite stays fast."""

    async def _noop_acquire(self: AsyncRateLimiter) -> None:
        return None

    monkeypatch.setattr(AsyncRateLimiter, "acquire", _noop_acquire)


@pytest.fixture
def mock_transport() -> RecordingMockTransport:
    """Default offline MockTransport serving realistic biomedical fixtures."""
    return make_mock_transport()


@pytest.fixture
def tmp_settings(tmp_path: Path) -> Settings:
    """Settings isolated to pytest tmp_path."""
    return make_settings(tmp_path)
