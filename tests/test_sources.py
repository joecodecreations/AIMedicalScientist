"""Tests for biomedical data sources, DiskCache, and HTTP retry/backoff."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from aims.models import Mode
from aims.sources.base import DiskCache, HTTPClient, SourceError
from aims.sources.clinicaltrials import ClinicalTrialsClient, parse_trials_json, trial_to_source
from aims.sources.openfda import OpenFDAClient
from aims.sources.pubchem import PubChemClient
from aims.sources.pubmed import PubMedClient, parse_pubmed_xml
from tests.conftest import load_fixture_json, load_fixture_text, make_mock_transport


def test_pubmed_xml_parsing_labelled_abstract_authors_year_types() -> None:
    xml_text = load_fixture_text("pubmed_efetch.xml")
    sources = parse_pubmed_xml(xml_text)

    assert len(sources) == 2

    first = sources[0]
    assert first.id == "PMID:38000001"
    assert first.kind == "pubmed"
    assert first.title == (
        "Targeted Therapy Advances in Non-Small Cell Lung Cancer: A Systematic Review"
    )
    assert first.url == "https://pubmed.ncbi.nlm.nih.gov/38000001/"
    assert first.year == 2024
    assert first.journal == "Journal of Clinical Oncology"
    assert first.authors == ["Smith J", "Patel Arjun", "Thoracic Oncology Consortium"]
    assert first.publication_types == ["Systematic Review", "Review"]
    assert "BACKGROUND:" in first.snippet
    assert "METHODS:" in first.snippet
    assert "RESULTS:" in first.snippet
    assert "UNLABELLED:" not in first.snippet
    assert "Safety profiles remained manageable" in first.snippet

    second = sources[1]
    assert second.id == "PMID:38000002"
    assert second.year == 2023  # extracted from MedlineDate
    assert second.journal == "N Engl J Med"  # ISOAbbreviation fallback
    assert second.authors == ["Chen M", "Gomez L"]
    assert "Randomized Controlled Trial" in second.publication_types


def test_pubmed_xml_parsing_empty_and_malformed() -> None:
    assert parse_pubmed_xml("   ") == []
    with pytest.raises(SourceError, match="Failed to parse PubMed XML"):
        parse_pubmed_xml("<PubmedArticleSet><unclosed>")


async def test_pubmed_client_search_via_mock_transport() -> None:
    transport = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = PubMedClient(http)
        sources = await client.search('"Lung Cancer"[Title/Abstract]', retmax=4)

    assert len(sources) == 2
    assert [s.id for s in sources] == ["PMID:38000001", "PMID:38000002"]
    assert len(transport.calls) == 2


def test_clinicaltrials_parsing_and_source_conversion() -> None:
    data = load_fixture_json("clinicaltrials.json")
    trials = parse_trials_json(data)

    assert len(trials) == 2
    t1 = trials[0]
    assert t1.nct_id == "NCT05000001"
    assert t1.status == "RECRUITING"
    assert t1.phases == ["PHASE3"]
    assert t1.conditions == ["Non-Small Cell Lung Cancer"]
    assert t1.interventions == ["Osimertinib", "Carboplatin"]
    assert t1.url == "https://clinicaltrials.gov/study/NCT05000001"

    src = trial_to_source(t1)
    assert src.id == "NCT05000001"
    assert src.kind == "clinicaltrials"
    assert "RECRUITING" in src.snippet
    assert "Osimertinib" in src.snippet


async def test_clinicaltrials_client_uses_mode_query_param() -> None:
    transport = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = ClinicalTrialsClient(http)
        med_trials = await client.search("Lung Cancer", mode=Mode.medical, page_size=5)
        res_trials = await client.search("Metformin", mode=Mode.research, page_size=5)

    assert len(med_trials) == 2
    assert len(res_trials) == 2
    assert "query.cond" in transport.calls[0].url.params
    assert "query.intr" in transport.calls[1].url.params


async def test_openfda_fetch_label_and_404_returns_none() -> None:
    transport_ok = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport_ok) as http:
        client = OpenFDAClient(http)
        label = await client.fetch_label("Metformin")

    assert label is not None
    assert label.set_id == "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    assert label.effective_year == 2024
    assert "METFORMIN" in label.display_name
    src = label.source_for_fields(("dosage_and_administration",), suffix="dosage")
    assert src is not None
    assert src.id.endswith(":dosage")
    assert "500 mg" in src.snippet

    transport_404 = make_mock_transport(status_overrides={"api.fda.gov": 404})
    async with HTTPClient(use_cache=False, transport=transport_404) as http:
        client = OpenFDAClient(http)
        missing = await client.fetch_label("NonexistentCompoundXYZ")

    assert missing is None


async def test_pubchem_fetch_compound_and_404_returns_none() -> None:
    transport_ok = make_mock_transport()
    async with HTTPClient(use_cache=False, transport=transport_ok) as http:
        client = PubChemClient(http)
        compound = await client.fetch_compound("Metformin")

    assert compound is not None
    assert compound.cid == 4091
    assert compound.formula == "C4H11N5"
    assert compound.weight == "129.16"
    assert compound.smiles == "CN(C)C(=N)N=C(N)N"
    assert compound.description is not None
    assert "biguanide" in compound.description.lower()

    src = compound.to_source()
    assert src.id == "PUBCHEM:4091"
    assert src.kind == "pubchem"

    transport_404 = make_mock_transport(status_overrides={"pubchem.ncbi.nlm.nih.gov": 404})
    async with HTTPClient(use_cache=False, transport=transport_404) as http:
        client = PubChemClient(http)
        missing = await client.fetch_compound("UnknownMolecule999")

    assert missing is None


async def test_disk_cache_hit_and_no_cache_behavior(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path / "cache", ttl_days=7)
    transport = make_mock_transport()

    # With caching enabled: second identical request must not reach transport.
    async with HTTPClient(cache=cache, use_cache=True, transport=transport) as http:
        client = ClinicalTrialsClient(http)
        first = await client.search("Lung Cancer", mode=Mode.medical, page_size=5)
        second = await client.search("Lung Cancer", mode=Mode.medical, page_size=5)

    assert len(first) == 2
    assert len(second) == 2
    assert len(transport.calls) == 1

    # With use_cache=False (--no-cache): every call reaches the transport.
    async with HTTPClient(cache=cache, use_cache=False, transport=transport) as http:
        client = ClinicalTrialsClient(http)
        await client.search("Lung Cancer", mode=Mode.medical, page_size=5)
        await client.search("Lung Cancer", mode=Mode.medical, page_size=5)

    assert len(transport.calls) == 3


async def test_retry_backoff_on_429_then_200(monkeypatch: pytest.MonkeyPatch) -> None:
    sleep_delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleep_delays.append(delay)

    monkeypatch.setattr("aims.sources.base.asyncio.sleep", _fake_sleep)

    attempts = 0
    trials_payload = load_fixture_json("clinicaltrials.json")

    def _custom_handler(request: httpx.Request) -> httpx.Response | None:
        nonlocal attempts
        if request.url.host == "clinicaltrials.gov":
            attempts += 1
            if attempts == 1:
                return httpx.Response(429, headers={"Retry-After": "1.5"}, json={"error": "rate"})
            return httpx.Response(200, json=trials_payload)
        return None

    transport = make_mock_transport(custom_handler=_custom_handler)
    async with HTTPClient(use_cache=False, max_retries=2, transport=transport) as http:
        client = ClinicalTrialsClient(http)
        trials = await client.search("Lung Cancer", mode=Mode.medical, page_size=5)

    assert len(trials) == 2
    assert attempts == 2
    assert sleep_delays == [1.5]
