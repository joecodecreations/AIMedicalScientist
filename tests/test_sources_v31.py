"""Offline tests for v3.1 public-data clients and study_type classification."""

from __future__ import annotations

import json

import httpx
import pytest

from aims.sources.base import HTTPClient, SourceError
from aims.sources.clinicaltrials import ClinicalTrialsClient
from aims.sources.drugsfda import DrugsFDAClient
from aims.sources.drugsfda import to_source as drugsfda_to_source
from aims.sources.europepmc import EuropePMCClient
from aims.sources.medlineplus import MedlinePlusClient
from aims.sources.medlineplus import to_source as medlineplus_to_source
from aims.sources.nih_reporter import NIHReporterClient
from aims.sources.nih_reporter import to_source as nih_to_source
from aims.sources.openalex import OpenAlexClient
from aims.sources.pubmed import parse_pubmed_xml
from aims.study_types import STUDY_TYPE_LABELS, STUDY_TYPE_ORDER, classify_study_type


def test_classify_study_type_ranking_and_labels() -> None:
    assert set(STUDY_TYPE_ORDER) == set(STUDY_TYPE_LABELS.keys())
    assert classify_study_type(["Practice Guideline", "Review"]) == "guideline"
    assert classify_study_type(["Consensus Development Conference"]) == "guideline"
    assert classify_study_type(["Meta-Analysis", "Systematic Review"]) == "meta_analysis"
    assert classify_study_type(["Systematic Review", "Review"]) == "systematic_review"
    assert classify_study_type(["Randomized Controlled Trial", "Clinical Trial"]) == "rct"
    assert classify_study_type(["Clinical Trial, Phase III"]) == "clinical_trial"
    assert classify_study_type(["Controlled Clinical Trial"]) == "clinical_trial"
    assert classify_study_type(["Observational Study"]) == "observational"
    assert classify_study_type(["Multicenter Study"]) == "observational"
    assert classify_study_type(["Review"]) == "review"
    assert classify_study_type(["Case Reports"]) == "case_report"
    assert classify_study_type([], is_preprint=True) == "preprint"
    assert classify_study_type(["Journal Article"]) == "other"


def test_pubmed_xml_sets_study_type() -> None:
    xml_doc = """<?xml version="1.0"?>
    <PubmedArticleSet>
      <PubmedArticle>
        <MedlineCitation>
          <PMID>39000001</PMID>
          <Article>
            <ArticleTitle>Randomized Trial of Example Therapy.</ArticleTitle>
            <PublicationTypeList>
              <PublicationType>Journal Article</PublicationType>
              <PublicationType>Randomized Controlled Trial</PublicationType>
            </PublicationTypeList>
          </Article>
        </MedlineCitation>
      </PubmedArticle>
    </PubmedArticleSet>
    """
    sources = parse_pubmed_xml(xml_doc)
    assert len(sources) == 1
    assert sources[0].publication_types == ["Journal Article", "Randomized Controlled Trial"]
    assert sources[0].study_type == "rct"


async def test_europepmc_sets_study_type() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "resultList": {
                    "result": [
                        {
                            "id": "38000002",
                            "source": "MED",
                            "pmid": "38000002",
                            "title": "Meta-analysis of psoriasis biologics.",
                            "pubTypeList": {"pubType": ["Meta-Analysis", "Journal Article"]},
                        },
                        {
                            "id": "PPR999",
                            "source": "PPR",
                            "title": "Preprint on skin immunology.",
                            "pubTypeList": {"pubType": ["Preprint"]},
                        },
                    ]
                }
            },
        )

    transport = httpx.MockTransport(_handler)
    async with HTTPClient(use_cache=False, transport=transport) as http:
        sources = await EuropePMCClient(http).search("psoriasis", limit=2)

    assert len(sources) == 2
    assert sources[0].study_type == "meta_analysis"
    assert sources[1].study_type == "preprint"


async def test_drugsfda_approvals_prefer_originator_and_brand_fallback() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        search = request.url.params.get("search", "")
        if 'openfda.generic_name:"adalimumab"' in search:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "application_number": "ANDA200001",
                            "sponsor_name": "GENERIC CO",
                            "openfda": {
                                "brand_name": ["ADALIMUMAB GENERIC"],
                                "generic_name": ["ADALIMUMAB"],
                            },
                            "products": [{"route": "SUBCUTANEOUS", "dosage_form": "INJECTION"}],
                            "submissions": [
                                {
                                    "submission_type": "ORIG",
                                    "submission_status": "AP",
                                    "submission_status_date": "20230115",
                                }
                            ],
                        },
                        {
                            "application_number": "BLA125057",
                            "sponsor_name": "ABBVIE INC",
                            "openfda": {
                                "brand_name": ["HUMIRA"],
                                "generic_name": ["ADALIMUMAB"],
                            },
                            "products": [{"route": "SUBCUTANEOUS", "dosage_form": "INJECTION"}],
                            "submissions": [
                                {
                                    "submission_type": "ORIG",
                                    "submission_status": "AP",
                                    "submission_status_date": "20021231",
                                },
                                {
                                    "submission_type": "SUPPL",
                                    "submission_status": "AP",
                                    "submission_status_date": "20240310",
                                    "submission_class_code_description": "Efficacy",
                                },
                            ],
                        },
                    ]
                },
            )
        if 'openfda.generic_name:"Cosentyx"' in search:
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
        if 'openfda.brand_name:"Cosentyx"' in search:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "application_number": "BLA125504",
                            "sponsor_name": "NOVARTIS",
                            "openfda": {
                                "brand_name": ["COSENTYX"],
                                "generic_name": ["SECUKINUMAB"],
                            },
                            "products": [{"route": "SUBCUTANEOUS", "dosage_form": "INJECTION"}],
                            "submissions": [
                                {
                                    "submission_type": "ORIG",
                                    "submission_status": "AP",
                                    "submission_status_date": "20150121",
                                }
                            ],
                        }
                    ]
                },
            )
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})

    transport = httpx.MockTransport(_handler)
    async with HTTPClient(use_cache=False, transport=transport) as http:
        approvals = await DrugsFDAClient(http).approvals_for(["adalimumab", "Cosentyx"])

    assert [a.application_number for a in approvals] == ["BLA125504", "BLA125057"]
    humira = approvals[1]
    assert humira.approval_date == "2002-12-31"
    assert humira.latest_action_date == "2024-03-10"
    assert humira.latest_action == "Supplement: Efficacy"
    assert humira.url.endswith("ApplNo=125057")

    src = drugsfda_to_source(humira)
    assert src.id == "FDA-APP:BLA125057"
    assert src.kind == "drugsfda"
    assert "ABBVIE" in src.snippet


async def test_nih_reporter_search_and_funding_by_year() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        fys = body["criteria"]["fiscal_years"]
        if len(fys) == 3:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "appl_id": 10999888,
                            "project_num": "5R01AR012345-04",
                            "project_title": "IL-17 PATHWAYS IN PSORIASIS",
                            "organization": {"org_name": "UNIVERSITY OF MICHIGAN"},
                            "principal_investigators": [{"full_name": "Jane Doe"}],
                            "fiscal_year": 2025,
                            "award_amount": 650000,
                            "agency_ic_admin": {"abbreviation": "NIAMS"},
                            "project_start_date": "2022-04-01T00:00:00",
                            "project_end_date": "2027-03-31T00:00:00",
                            "abstract_text": "Investigating IL-17 signaling in psoriatic skin.",
                        }
                    ]
                },
            )
        fy = fys[0]
        if fy % 2 == 0:
            return httpx.Response(500, json={"error": "server"})
        return httpx.Response(
            200,
            json={"results": [{"award_amount": 100000}, {"award_amount": 250000}]},
        )

    transport = httpx.MockTransport(_handler)
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport) as http:
        client = NIHReporterClient(http)
        projects = await client.search("Psoriasis", limit=5)
        totals = await client.funding_by_year("Psoriasis", years=4)

    assert len(projects) == 1
    proj = projects[0]
    assert proj.project_num == "5R01AR012345-04"
    assert proj.title == "Il-17 Pathways In Psoriasis"
    assert proj.start_date == "2022-04-01"
    assert proj.end_date == "2027-03-31"
    assert proj.institute == "NIAMS"
    assert proj.url == "https://reporter.nih.gov/project-details/10999888"

    src = nih_to_source(proj)
    assert src.id == "NIH:5R01AR012345-04"
    assert src.kind == "nih_reporter"

    assert len(totals) == 2
    assert all(val == 350000 for val in totals.values())


async def test_medlineplus_search_and_xxe_rejection() -> None:
    xml_ok = """<?xml version="1.0" encoding="UTF-8"?>
    <nlmSearchResult>
      <list num="1" start="0" per="3">
        <document rank="0" url="https://medlineplus.gov/psoriasis.html">
          <content name="title">&lt;span class="qt0"&gt;Psoriasis&lt;/span&gt;</content>
          <content name="organizationName">National Library of Medicine</content>
          <content name="FullSummary">&lt;p&gt;&lt;span class="qt0"&gt;Psoriasis&lt;/span&gt; is a skin disease.&lt;/p&gt;</content>
        </document>
      </list>
    </nlmSearchResult>
    """

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("term") == "xxe":
            return httpx.Response(200, text="<!DOCTYPE foo [<!ENTITY xxe 'bad'>]><r/>")
        return httpx.Response(200, text=xml_ok)

    transport = httpx.MockTransport(_handler)
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = MedlinePlusClient(http)
        resources = await client.search("Psoriasis", limit=3)
        with pytest.raises(SourceError):
            await client.search("xxe", limit=1)

    assert len(resources) == 1
    res = resources[0]
    assert res.title == "Psoriasis"
    assert res.summary == "Psoriasis is a skin disease."
    assert "<span" not in res.summary
    assert res.organization == "National Library of Medicine"

    src = medlineplus_to_source(res)
    assert src.id == "MEDLINEPLUS:psoriasis"
    assert src.kind == "medlineplus"


async def test_clinicaltrials_pipeline_filters_and_sorts() -> None:
    payload = {
        "studies": [
            {
                "hasResults": False,
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT200", "briefTitle": "Phase 2 Study"},
                    "designModule": {
                        "studyType": "INTERVENTIONAL",
                        "phases": ["PHASE2"],
                        "enrollmentInfo": {"count": 120},
                    },
                    "statusModule": {
                        "overallStatus": "RECRUITING",
                        "startDateStruct": {"date": "2025-01-10"},
                        "primaryCompletionDateStruct": {"date": "2027-01-10"},
                    },
                    "armsInterventionsModule": {
                        "interventions": [{"name": "Drug A", "type": "DRUG"}]
                    },
                    "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Sponsor A"}},
                    "contactsLocationsModule": {
                        "locations": [{"country": "United States"}, {"country": "United States"}]
                    },
                },
            },
            {
                "hasResults": True,
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT300", "briefTitle": "Phase 3 Study"},
                    "designModule": {
                        "studyType": "INTERVENTIONAL",
                        "phases": ["PHASE3"],
                        "enrollmentInfo": {"count": 450},
                    },
                    "statusModule": {
                        "overallStatus": "COMPLETED",
                        "startDateStruct": {"date": "2023-06-01"},
                        "resultsFirstPostDateStruct": {"date": "2025-05-01"},
                    },
                    "armsInterventionsModule": {
                        "interventions": [{"name": "Biologic B", "type": "BIOLOGICAL"}]
                    },
                    "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Sponsor B"}},
                    "contactsLocationsModule": {
                        "locations": [{"country": "Germany"}, {"country": "France"}]
                    },
                },
            },
            {
                "hasResults": False,
                "protocolSection": {
                    "identificationModule": {
                        "nctId": "NCT999",
                        "briefTitle": "Completed Without Results",
                    },
                    "designModule": {"studyType": "INTERVENTIONAL", "phases": ["PHASE3"]},
                    "statusModule": {"overallStatus": "COMPLETED"},
                },
            },
        ]
    }

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=payload))
    async with HTTPClient(use_cache=False, transport=transport) as http:
        trials = await ClinicalTrialsClient(http).pipeline("Psoriasis", limit=10)

    assert [t.nct_id for t in trials] == ["NCT300", "NCT200"]
    assert trials[0].phase == "Phase 3"
    assert trials[0].has_results is True
    assert trials[0].countries == ["Germany", "France"]
    assert trials[1].countries == ["United States"]
    assert trials[1].enrollment == 120


async def test_openalex_citation_counts_batching_and_partial_failure() -> None:
    calls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        flt = request.url.params.get("filter", "")
        calls.append(flt)
        if len(calls) == 2:
            return httpx.Response(500, json={"error": "rate"})
        return httpx.Response(
            200,
            json={
                "results": [
                    {"ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/111"}, "cited_by_count": 42},
                    {"ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/222"}, "cited_by_count": 7},
                ]
            },
        )

    pmids = [f"PMID:{i}" for i in range(1, 56)]
    transport = httpx.MockTransport(_handler)
    async with HTTPClient(use_cache=False, max_retries=0, transport=transport) as http:
        counts = await OpenAlexClient(http).citation_counts(pmids)

    assert len(calls) == 2
    assert counts == {"111": 42, "222": 7}
