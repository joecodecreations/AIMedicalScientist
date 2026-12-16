"""Tests for enrichment orchestration, image placement, Open Targets errors, and Wikipedia captions."""

from __future__ import annotations

from pathlib import Path
from typing import TypeVar

import httpx
from pydantic import BaseModel

from aims.config import ReportOptions
from aims.enrich import (
    ImagePlacementItem,
    ImagePlacements,
    assign_image_placements,
    gather_enrichment,
)
from aims.models import Finding, Mode, Report, ReportImage, Section
from aims.pipeline import ProgressEvent
from aims.sources.base import HTTPClient
from aims.sources.opentargets import OpenTargetsClient
from aims.sources.wikipedia import WikipediaClient
from tests.conftest import load_fixture_json, make_mock_transport, make_settings

T = TypeVar("T", bound=BaseModel)


async def test_opentargets_graphql_errors_return_empty() -> None:
    def _gql_err(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "api.platform.opentargets.org":
            return httpx.Response(
                200,
                json={"errors": [{"message": "Cannot query field 'knownDrugs'"}], "data": None},
            )
        return None

    transport = make_mock_transport(custom_handler=_gql_err)
    async with HTTPClient(use_cache=False, transport=transport) as http:
        client = OpenTargetsClient(http)
        assert await client.disease_drugs("EFO_0003060") == []
        assert await client.drug_profile("CHEMBL1431") == {"known_drugs": [], "mechanisms": []}


async def test_wikipedia_german_caption_falls_back_to_display_title() -> None:
    commons = load_fixture_json("commons_imageinfo.json")
    # Force a German ImageDescription on the gallery image and blank out its media-list caption
    media = load_fixture_json("wikipedia_media_list.json")
    for item in media["items"]:
        if item.get("title") == "File:NSCLC_diagram.svg":
            item["caption"] = {"text": ""}
    for page in commons["query"]["pages"].values():
        if page.get("title") == "File:NSCLC diagram.svg":
            page["imageinfo"][0]["extmetadata"]["ImageDescription"] = {
                "value": "Darstellung der Lunge und der Atemwege während der Untersuchung"
            }

    seen_lang: list[str | None] = []

    def _handler(request: httpx.Request) -> httpx.Response | None:
        if request.url.host == "en.wikipedia.org" and "/page/media-list/" in request.url.path:
            return httpx.Response(200, json=media)
        if request.url.host == "commons.wikimedia.org":
            seen_lang.append(request.url.params.get("iiextmetadatalanguage"))
            return httpx.Response(200, json=commons)
        return None

    transport = make_mock_transport(custom_handler=_handler)
    async with HTTPClient(use_cache=False, transport=transport) as http:
        images = await WikipediaClient(http).fetch_images("Non-small-cell lung cancer")

    assert seen_lang == ["en"]
    diagram = next(img for img in images if img.id == "nsclc-diagram")
    assert diagram.caption == "NSCLC diagram"


async def test_gather_enrichment_medical_and_research(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    transport = make_mock_transport()
    events: list[ProgressEvent] = []
    report_dir = tmp_path / "data" / "medical" / "lung-cancer"

    async with HTTPClient(use_cache=False, transport=transport) as http:
        med = await gather_enrichment(
            "Lung Cancer",
            Mode.medical,
            ReportOptions(mode=Mode.medical, enrich=True, images=True),
            http=http,
            settings=settings,
            report_dir=report_dir,
            emit=events.append,
        )

    assert med.wiki_summary is not None
    assert len(med.images) == 2
    assert all(
        img.filename and (report_dir / "images" / img.filename).is_file() for img in med.images
    )
    assert len(med.gene_associations) == 3
    assert len(med.known_drugs) == 2
    assert "OT:EFO_0003060" in med.extra_sources
    assert med.adverse_events == []
    assert med.faers_total is None
    assert len(med.publications_by_year) > 0
    assert med.publications_total_5y is not None
    assert med.trials_summary is not None
    assert any(e.type == "discovery" and e.data["kind"] == "gene" for e in events)
    assert any(e.type == "discovery" and e.data["kind"] == "summary" for e in events)
    assert any(e.type == "discovery" and e.data["kind"] == "image" for e in events)

    # Research mode with compound_cid and images=False
    res_dir = tmp_path / "data" / "research" / "metformin"
    async with HTTPClient(use_cache=False, transport=transport) as http:
        res_no_img = await gather_enrichment(
            "Metformin",
            Mode.research,
            ReportOptions(mode=Mode.research, enrich=True, images=False),
            http=http,
            settings=settings,
            report_dir=res_dir,
            emit=None,
            compound_cid=4091,
            compound_name="Metformin",
        )
    assert res_no_img.images == []
    assert res_no_img.faers_total == 185420
    assert len(res_no_img.adverse_events) == 3
    assert "OT:CHEMBL1431" in res_no_img.extra_sources


async def test_assign_image_placements_heuristic_and_llm() -> None:
    def _make_report() -> Report:
        return Report(
            topic="Metformin",
            mode=Mode.research,
            sections=[
                Section(
                    key="overview",
                    title="Overview & Identity",
                    description="",
                    findings=[Finding(title="Anatomy overview", summary="Summary.")],
                ),
                Section(
                    key="mechanism_of_action",
                    title="Mechanism of Action",
                    description="",
                    findings=[Finding(title="AMPK pathway", summary="Summary.")],
                ),
            ],
            images=[
                ReportImage(
                    id="hero-1",
                    kind="wikimedia",
                    title="Lead photo",
                    caption="Lead photo",
                    source_url="https://example.org/hero",
                    remote_url="https://example.org/hero.jpg",
                    role="hero",
                ),
                ReportImage(
                    id="img-anatomy",
                    kind="wikimedia",
                    title="Organ anatomy diagram",
                    caption="Cross-section diagram",
                    source_url="https://example.org/1",
                    remote_url="https://example.org/1.png",
                ),
                ReportImage(
                    id="img-molecule",
                    kind="pubchem_structure",
                    title="Metformin chemical structure",
                    caption="2D molecular formula",
                    source_url="https://example.org/2",
                    remote_url="https://example.org/2.png",
                ),
                ReportImage(
                    id="img-misc",
                    kind="wikimedia",
                    title="Building exterior",
                    caption="Historical clinic exterior",
                    source_url="https://example.org/3",
                    remote_url="https://example.org/3.jpg",
                ),
            ],
        )

    # Heuristic fallback (provider=None)
    rep_h = _make_report()
    await assign_image_placements(rep_h, None)
    by_id = {i.id: i for i in rep_h.images}
    assert by_id["hero-1"].role == "hero"
    assert by_id["img-anatomy"].role == "inline"
    assert by_id["img-anatomy"].section_key == "overview"
    assert by_id["img-molecule"].role == "inline"
    assert by_id["img-molecule"].section_key == "mechanism_of_action"
    assert by_id["img-misc"].role == "gallery"
    assert by_id["img-misc"].section_key is None

    # Structured LLM placement respecting max 2 per section and optional caption_en
    class _FakePlacementProvider:
        name = "fake"
        model = "fake-1"

        async def generate(self, *, system: str, user: str, schema: type[T]) -> T:
            return schema.model_validate(
                ImagePlacements(
                    placements=[
                        ImagePlacementItem(
                            image_id="img-anatomy",
                            section_key="overview",
                            caption_en="Cross-section anatomy diagram",
                        ),
                        ImagePlacementItem(
                            image_id="img-molecule",
                            section_key="overview",
                            caption_en=None,
                        ),
                        ImagePlacementItem(image_id="img-misc", section_key="overview"),
                    ]
                ).model_dump()
            )

    rep_llm = _make_report()
    await assign_image_placements(rep_llm, _FakePlacementProvider())
    by_id_llm = {i.id: i for i in rep_llm.images}
    assert by_id_llm["hero-1"].role == "hero"
    inline_in_overview = [
        i for i in rep_llm.images if i.role == "inline" and i.section_key == "overview"
    ]
    assert len(inline_in_overview) == 2
    assert by_id_llm["img-misc"].role == "gallery"
    assert by_id_llm["img-anatomy"].caption == "Cross-section anatomy diagram"
    assert by_id_llm["img-anatomy"].title == "Organ anatomy diagram"
    assert by_id_llm["img-molecule"].caption == "2D molecular formula"
