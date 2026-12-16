"""Tests for Wikipedia, OpenTargets, EuropePMC, FAERS, PubChem structure, PubMed counts, and Trials summarize."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from aims.models import Mode
from aims.sources.base import DiskCache, HTTPClient, SourceError
from aims.sources.clinicaltrials import ClinicalTrialsClient, normalize_phase
from aims.sources.europepmc import EuropePMCClient
from aims.sources.faers import FAERSClient
from aims.sources.opentargets import OpenTargetsClient
from aims.sources.pubchem import structure_image
from aims.sources.pubmed import PubMedClient
from aims.sources.wikipedia import WikipediaClient
from tests.conftest import load_fixture_json, make_mock_transport


async def test_wikipedia_summary_and_404_search_fallback() -> None:
    transport = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = WikipediaClient(http)
        summary = await client.fetch_summary("Non-small-cell lung cancer")

    assert summary is not None
    assert summary.title == "Non-small-cell lung cancer"
    assert "epithelial lung cancer" in summary.extract
    assert summary.page_url == "https://en.wikipedia.org/wiki/Non-small-cell_lung_cancer"
    assert summary.lead_image_url is not None

    # 404 on first summary call triggers search fallback and second summary fetch
    wiki_summary = load_fixture_json("wikipedia_summary.json")

    def _fallback_handler(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "en.wikipedia.org" and request.url.path.endswith("/NSCLC_typo"):
            return httpx.Response(404, json={"title": "Not found"})
        if request.url.host == "en.wikipedia.org" and request.url.path.endswith(
            "/Non-small-cell_lung_cancer"
        ):
            return httpx.Response(200, json=wiki_summary)
        return None

    transport_fb = make_mock_transport(custom_handler=_fallback_handler)
    async with HTTPClient(use_cache=False, transport=transport_fb) as http:
        client = WikipediaClient(http)
        fb = await client.fetch_summary("NSCLC typo")

    assert fb is not None
    assert fb.title == "Non-small-cell lung cancer"
    assert len(transport_fb.calls) == 3


async def test_wikipedia_images_filtering_and_download(tmp_path: Path) -> None:
    transport = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = WikipediaClient(http)
        images = await client.fetch_images("Non-small-cell lung cancer", limit=8)

        # Kept: Lung_cancer_histology.jpg (hero, CC BY-SA 4.0) + NSCLC_diagram.svg (gallery, PD, width 800 -> png thumb)
        # Dropped: Ambox_important_icon.svg (icon/ambox), Wikipedia_logo_v2.svg (logo/wiki),
        #          Tiny_thumbnail.png (<400px), Copyrighted_scan.jpg (Fair use), Small_svg_chart.svg (svg <600px)
        assert len(images) == 2
        hero, diagram = images
        assert hero.role == "hero"
        assert hero.id == "lung-cancer-histology"
        assert hero.kind == "wikimedia"
        assert hero.credit == "Dr. Jane Path"
        assert hero.license == "CC BY-SA 4.0"
        assert hero.caption == "Histopathology of pulmonary adenocarcinoma."
        assert hero.filename is None

        assert diagram.role == "gallery"
        assert diagram.id == "nsclc-diagram"
        assert diagram.mime == "image/png"
        assert diagram.remote_url.endswith(".png")
        assert "NSCLC staging" in diagram.caption

        dest = tmp_path / "images"
        downloaded = await client.download_image(hero, dest)
        assert downloaded.filename == "lung-cancer-histology.jpg"
        assert (dest / "lung-cancer-histology.jpg").exists()

        # Non-image content-type or 500 -> returns unchanged (filename None)
        def _bad_image(request: httpx.Request) -> httpx.Response | None:
            if request.url.host == "upload.wikimedia.org":
                return httpx.Response(
                    200, text="<html>not an image</html>", headers={"Content-Type": "text/html"}
                )
            return None

    bad_transport = make_mock_transport(custom_handler=_bad_image)
    async with HTTPClient(use_cache=False, max_retries=0, transport=bad_transport) as http:
        client = WikipediaClient(http)
        unchanged = await client.download_image(hero, tmp_path / "bad")
    assert unchanged.filename is None


async def test_wikipedia_500_returns_empty() -> None:
    transport = make_mock_transport(status_overrides={"en.wikipedia.org": 500})
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport) as http:
        client = WikipediaClient(http)
        assert await client.fetch_summary("Asthma") is None
        assert await client.fetch_images("Asthma") == []


def test_pubchem_structure_image() -> None:
    img = structure_image(4091, "Metformin")
    assert img.id == "pubchem-cid-4091"
    assert img.kind == "pubchem_structure"
    assert img.role == "hero"
    assert img.mime == "image/png"
    assert img.license == "Public domain (PubChem / NCBI)"
    assert img.source_url == "https://pubchem.ncbi.nlm.nih.gov/compound/4091"
    assert (
        img.remote_url
        == "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/4091/PNG?image_size=large"
    )


async def test_opentargets_queries_dedup_cache_and_source(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path / "cache", ttl_days=7)
    transport = make_mock_transport()
    async with HTTPClient(cache=cache, use_cache=True, transport=transport) as http:
        client = OpenTargetsClient(http)
        disease = await client.search_entity("non-small cell lung cancer", "disease")
        assert disease == ("EFO_0003060", "non-small cell lung carcinoma")

        # Second identical POST should hit disk cache
        disease_cached = await client.search_entity("non-small cell lung cancer", "disease")
        assert disease_cached == disease
        assert len(transport.calls) == 1

        drug = await client.search_entity("metformin", "drug")
        assert drug == ("CHEMBL1431", "METFORMIN")

        targets = await client.disease_targets("EFO_0003060", limit=15)
        assert [t.symbol for t in targets] == ["EGFR", "ALK", "KRAS"]
        assert targets[0].url == "https://platform.opentargets.org/target/ENSG00000146648"

        drugs = await client.disease_drugs("EFO_0003060", limit=25)
        # Osimertinib appeared twice (phase 3 and 4) -> deduped keeping max phase 4
        assert len(drugs) == 2
        assert drugs[0].name.lower() == "osimertinib"
        assert drugs[0].max_phase == 4.0
        assert drugs[1].name.lower() == "alectinib"

        profile = await client.drug_profile("CHEMBL1431")
        assert len(profile["mechanisms"]) == 2
        assert len(profile["known_drugs"]) == 2
        assert profile["known_drugs"][0].indication == "type 2 diabetes mellitus"
        assert profile["known_drugs"][0].max_phase == 4.0

        src = client.to_source(
            "EFO_0003060", "non-small cell lung carcinoma", targets=targets, drugs=drugs
        )
        assert src.id == "OT:EFO_0003060"
        assert src.kind == "opentargets"
        assert "EGFR" in src.snippet

    # Error tolerance on 500
    transport_err = make_mock_transport(status_overrides={"api.platform.opentargets.org": 500})
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport_err) as http:
        client = OpenTargetsClient(http)
        assert await client.search_entity("x", "disease") is None
        assert await client.disease_targets("EFO_0003060") == []
        assert await client.disease_drugs("EFO_0003060") == []
        assert await client.drug_profile("CHEMBL1431") == {"known_drugs": [], "mechanisms": []}


async def test_europepmc_search_and_preprints() -> None:
    transport = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = EuropePMCClient(http)
        articles = await client.search("NSCLC", limit=5)
        preprints = await client.search("NSCLC", limit=5, preprints_only=True)

    assert len(articles) == 2
    assert articles[0].id == "PMID:38000001"
    assert articles[0].kind == "europepmc"
    assert articles[0].cited_by == 142
    assert articles[0].open_access is True
    assert articles[0].is_preprint is False
    assert "<b>" not in articles[0].snippet
    assert articles[0].authors == ["Smith J", "Patel A", "Lee K"]

    assert articles[1].id == "EPMC:PMC:PMC9988776"
    assert articles[1].open_access is False

    assert len(preprints) == 1
    assert preprints[0].id == "EPMC:PPR:PPR812345"
    assert preprints[0].is_preprint is True
    assert preprints[0].url == "https://europepmc.org/article/PPR/PPR812345"
    assert "SRC:PPR" in transport.calls[1].url.params["query"]
    assert transport.calls[1].url.params["sort"] == "P_PDATE_D desc"

    # 500 -> raises SourceError so pipeline marks section status="error"
    transport_err = make_mock_transport(status_overrides={"www.ebi.ac.uk": 500})
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport_err) as http:
        with pytest.raises(SourceError):
            await EuropePMCClient(http).search("NSCLC")


async def test_faers_top_reactions_total_and_404() -> None:
    transport = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = FAERSClient(http)
        reactions = await client.top_reactions("metformin", limit=10)
        total = await client.total_reports("metformin")

    assert len(reactions) == 3
    assert reactions[0].term == "NAUSEA"
    assert reactions[0].count == 12450
    assert total == 185420

    transport_404 = make_mock_transport(status_overrides={"api.fda.gov": 404})
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport_404) as http:
        client = FAERSClient(http)
        assert await client.top_reactions("unknown") == []
        assert await client.total_reports("unknown") is None


async def test_pubmed_count_by_year_skips_failed_year() -> None:
    def _year_handler(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "eutils.ncbi.nlm.nih.gov" and request.url.path.endswith(
            "/esearch.fcgi"
        ):
            term = request.url.params.get("term", "")
            if "2022[pdat]" in term:
                return httpx.Response(500, json={"error": "boom"})
            if "2021[pdat]" in term:
                return httpx.Response(200, json={"esearchresult": {"count": "120"}})
            if "2023[pdat]" in term:
                return httpx.Response(200, json={"esearchresult": {"count": "185"}})
        return None

    transport = make_mock_transport(custom_handler=_year_handler)
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport) as http:
        client = PubMedClient(http)
        counts = await client.count_by_year('"NSCLC"[Title/Abstract]', 2021, 2023)

    assert counts == {2021: 120, 2023: 185}


def test_normalize_phase_variants() -> None:
    assert normalize_phase(["EARLY_PHASE1"]) == "Early Phase 1"
    assert normalize_phase(["PHASE1"]) == "Phase 1"
    assert normalize_phase(["PHASE1", "PHASE2"]) == "Phase 1/2"
    assert normalize_phase(["PHASE2"]) == "Phase 2"
    assert normalize_phase(["PHASE2", "PHASE3"]) == "Phase 2/3"
    assert normalize_phase(["PHASE3"]) == "Phase 3"
    assert normalize_phase(["PHASE4"]) == "Phase 4"
    assert normalize_phase(["NA"]) == "N/A"
    assert normalize_phase([]) == "N/A"


async def test_clinicaltrials_summarize_pagination_and_normalization() -> None:
    page1 = {
        "totalCount": 5,
        "nextPageToken": "tok-page-2",
        "studies": [
            {
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT1"},
                    "designModule": {"phases": ["PHASE1", "PHASE2"]},
                    "statusModule": {
                        "overallStatus": "RECRUITING",
                        "startDateStruct": {"date": "2023-05-01"},
                    },
                }
            },
            {
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT2"},
                    "designModule": {"phases": ["PHASE3"]},
                    "statusModule": {
                        "overallStatus": "COMPLETED",
                        "startDateStruct": {"date": "2022-01"},
                    },
                }
            },
        ],
    }
    page2 = {
        "studies": [
            {
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT3"},
                    "designModule": {"phases": ["NA"]},
                    "statusModule": {
                        "overallStatus": "RECRUITING",
                        "startDateStruct": {"date": "2023-11-15"},
                    },
                }
            }
        ]
    }

    def _paged_handler(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "clinicaltrials.gov" and request.url.path == "/api/v2/studies":
            if request.url.params.get("pageToken") == "tok-page-2":
                return httpx.Response(200, json=page2)
            return httpx.Response(200, json=page1)
        return None

    transport = make_mock_transport(custom_handler=_paged_handler)
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = ClinicalTrialsClient(http)
        summary = await client.summarize("NSCLC", mode=Mode.medical, max_studies=10)

    assert summary.total == 5
    assert summary.fetched == 3
    assert summary.by_phase == {"Phase 1/2": 1, "Phase 3": 1, "N/A": 1}
    assert summary.by_status == {"RECRUITING": 2, "COMPLETED": 1}
    assert summary.by_start_year == {2023: 2, 2022: 1}
    assert len(transport.calls) == 2
