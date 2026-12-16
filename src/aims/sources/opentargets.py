"""Open Targets Platform GraphQL v4 async client."""

from __future__ import annotations

import logging
from typing import Any, Literal

from aims.models import GeneAssociation, KnownDrug, Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, SourceError, truncate_text

logger = logging.getLogger(__name__)

OPENTARGETS_GRAPHQL_URL = "https://api.platform.opentargets.org/api/v4/graphql"

_SEARCH_ENTITY_QUERY = """
query($q: String!, $e: [String!]) {
  search(queryString: $q, entityNames: $e, page: {index: 0, size: 1}) {
    hits { id name entity }
  }
}
""".strip()

_DISEASE_TARGETS_QUERY = """
query($id: String!, $n: Int!) {
  disease(efoId: $id) {
    associatedTargets(page: {index: 0, size: $n}) {
      rows {
        score
        target { id approvedSymbol approvedName }
      }
    }
  }
}
""".strip()

_DISEASE_DRUGS_QUERY = """
query($id: String!) {
  disease(efoId: $id) {
    name
    drugAndClinicalCandidates {
      rows {
        maxClinicalStage
        drug {
          id
          name
          drugType
          mechanismsOfAction {
            rows {
              mechanismOfAction
              targets { approvedSymbol }
            }
          }
        }
      }
    }
  }
}
""".strip()

_DRUG_PROFILE_QUERY = """
query($id: String!) {
  drug(chemblId: $id) {
    name
    drugType
    maximumClinicalStage
    mechanismsOfAction {
      rows {
        mechanismOfAction
        targets { approvedSymbol }
      }
    }
    indications {
      rows {
        maxClinicalStage
        disease { name }
      }
    }
  }
}
""".strip()

_STAGE_TO_PHASE: dict[str, float] = {
    "APPROVAL": 4.0,
    "PHASE_4": 4.0,
    "PHASE_3": 3.0,
    "PHASE_2_3": 2.5,
    "PHASE_2": 2.0,
    "PHASE_1_2": 1.5,
    "PHASE_1": 1.0,
    "EARLY_PHASE_1": 0.5,
    "PRECLINICAL": 0.0,
}


def _to_float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stage_to_phase(value: Any) -> float | None:
    """Convert an Open Targets clinical stage enum (e.g. APPROVAL, PHASE_3) or number to a phase float."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    key = str(value).strip().upper()
    if not key or key == "UNKNOWN":
        return None
    if key in _STAGE_TO_PHASE:
        return _STAGE_TO_PHASE[key]
    return _to_float_or_none(key)


def to_source(
    entity_id: str,
    entity_name: str,
    *,
    entity_type: Literal["disease", "drug"] = "disease",
    targets: list[GeneAssociation] | None = None,
    drugs: list[KnownDrug] | None = None,
    mechanisms: list[str] | None = None,
) -> Source:
    """Build a citable Source summarising Open Targets associations for an entity."""
    parts: list[str] = []
    if targets:
        top_genes = ", ".join(f"{g.symbol} ({g.score:.2f})" for g in targets[:10])
        parts.append(f"Top associated targets: {top_genes}")
    if mechanisms:
        parts.append(f"Mechanisms of action: {'; '.join(mechanisms[:6])}")
    if drugs:
        drug_items = []
        for d in drugs[:10]:
            label = d.indication if entity_type == "drug" and d.indication else d.name
            if d.max_phase is not None:
                phase_str = f"{d.max_phase:g}"
                drug_items.append(f"{label} (Phase {phase_str})")
            else:
                drug_items.append(label)
        prefix = "Clinical indications" if entity_type == "drug" else "Known clinical drugs"
        parts.append(f"{prefix}: {', '.join(drug_items)}")

    path_segment = "drug" if entity_type == "drug" else "disease"
    url = f"https://platform.opentargets.org/{path_segment}/{entity_id}"
    return Source(
        id=f"OT:{entity_id}",
        kind="opentargets",
        title=f"Open Targets Platform: {entity_name} ({entity_id})",
        url=url,
        journal="Open Targets Platform",
        snippet=truncate_text(" | ".join(parts), max_chars=1500),
        publication_types=["Curated Target-Disease Database"],
    )


class OpenTargetsClient:
    """Async GraphQL client for the Open Targets Platform v4 API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(5.0)

    async def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any] | None:
        payload = {"query": query, "variables": variables}
        data = await self.http.post_json(
            OPENTARGETS_GRAPHQL_URL,
            json=payload,
            rate_limiter=self.rate_limiter,
            allow_404=True,
        )
        if not isinstance(data, dict):
            return None
        if data.get("errors"):
            logger.debug("Open Targets GraphQL errors: %s", data["errors"])
            return None
        result = data.get("data")
        return result if isinstance(result, dict) else None

    async def search_entity(
        self,
        topic: str,
        entity: Literal["disease", "drug"],
    ) -> tuple[str, str] | None:
        """Resolve a topic string to an Open Targets (id, name) pair for a disease or drug."""
        clean = topic.strip()
        if not clean:
            return None
        try:
            data = await self._query(_SEARCH_ENTITY_QUERY, {"q": clean, "e": [entity]})
            if not data:
                return None
            hits = (data.get("search") or {}).get("hits") or []
            if not hits or not isinstance(hits[0], dict):
                return None
            entity_id = str(hits[0].get("id") or "").strip()
            name = str(hits[0].get("name") or "").strip()
            if not entity_id or not name:
                return None
            return entity_id, name
        except (SourceError, KeyError, TypeError, ValueError):
            return None

    async def disease_targets(self, efo_id: str, limit: int = 15) -> list[GeneAssociation]:
        """Return top gene/target associations for an Open Targets disease EFO ID."""
        clean_id = efo_id.strip()
        if not clean_id or limit <= 0:
            return []
        try:
            data = await self._query(_DISEASE_TARGETS_QUERY, {"id": clean_id, "n": limit})
            if not data:
                return []
            disease = data.get("disease") or {}
            rows = (disease.get("associatedTargets") or {}).get("rows") or []
            associations: list[GeneAssociation] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                target = row.get("target") or {}
                if not isinstance(target, dict):
                    continue
                symbol = str(target.get("approvedSymbol") or "").strip()
                ensembl = str(target.get("id") or "").strip()
                if not symbol:
                    continue
                score = _to_float_or_none(row.get("score"))
                associations.append(
                    GeneAssociation(
                        symbol=symbol,
                        name=str(target.get("approvedName") or "").strip(),
                        score=score if score is not None else 0.0,
                        ensembl_id=ensembl,
                        url=f"https://platform.opentargets.org/target/{ensembl}" if ensembl else "",
                    )
                )
            return associations
        except (SourceError, KeyError, TypeError, ValueError):
            return []

    async def disease_drugs(self, efo_id: str, limit: int = 25) -> list[KnownDrug]:
        """Return known clinical drugs for a disease, deduplicated by drug name keeping max phase."""
        clean_id = efo_id.strip()
        if not clean_id or limit <= 0:
            return []
        try:
            data = await self._query(_DISEASE_DRUGS_QUERY, {"id": clean_id})
            if not data:
                return []
            disease = data.get("disease") or {}
            disease_name = str(disease.get("name") or "").strip()
            rows = (disease.get("drugAndClinicalCandidates") or {}).get("rows") or []
            deduped: dict[str, KnownDrug] = {}
            for row in rows:
                if not isinstance(row, dict):
                    continue
                drug_obj = row.get("drug") or {}
                if not isinstance(drug_obj, dict):
                    continue
                name = str(drug_obj.get("name") or "").strip()
                if not name:
                    continue
                drug_id = str(drug_obj.get("id") or "").strip()
                phase = _stage_to_phase(row.get("maxClinicalStage"))

                mechanism = ""
                target_symbol = ""
                moa_rows = (drug_obj.get("mechanismsOfAction") or {}).get("rows") or []
                for moa_row in moa_rows:
                    if not isinstance(moa_row, dict):
                        continue
                    if not mechanism:
                        mechanism = str(moa_row.get("mechanismOfAction") or "").strip()
                    if not target_symbol:
                        for t in moa_row.get("targets") or []:
                            if isinstance(t, dict) and t.get("approvedSymbol"):
                                target_symbol = str(t["approvedSymbol"]).strip()
                                break
                    if mechanism and target_symbol:
                        break

                candidate = KnownDrug(
                    name=name,
                    drug_type=str(drug_obj.get("drugType") or "").strip(),
                    mechanism=mechanism,
                    max_phase=phase,
                    target=target_symbol,
                    indication=disease_name,
                    url=f"https://platform.opentargets.org/drug/{drug_id}" if drug_id else "",
                )
                key = name.lower()
                existing = deduped.get(key)
                if existing is None or (
                    candidate.max_phase is not None
                    and (existing.max_phase is None or candidate.max_phase > existing.max_phase)
                ):
                    deduped[key] = candidate

            ranked = sorted(
                deduped.values(),
                key=lambda d: (-(d.max_phase if d.max_phase is not None else -1.0), d.name.lower()),
            )
            return ranked[:limit]
        except (SourceError, KeyError, TypeError, ValueError):
            return []

    async def drug_profile(self, chembl_id: str) -> dict[str, Any]:
        """Return clinical indications (top 25 by phase) and mechanisms of action for a ChEMBL drug."""
        clean_id = chembl_id.strip()
        if not clean_id:
            return {"known_drugs": [], "mechanisms": []}
        try:
            data = await self._query(_DRUG_PROFILE_QUERY, {"id": clean_id})
            if not data:
                return {"known_drugs": [], "mechanisms": []}
            drug = data.get("drug")
            if not isinstance(drug, dict):
                return {"known_drugs": [], "mechanisms": []}

            drug_name = str(drug.get("name") or clean_id).strip()
            drug_type = str(drug.get("drugType") or "").strip()
            drug_url = f"https://platform.opentargets.org/drug/{clean_id}"

            mechanisms: list[str] = []
            seen_mechs: set[str] = set()
            target_symbols: list[str] = []
            moa_rows = (drug.get("mechanismsOfAction") or {}).get("rows") or []
            for row in moa_rows:
                if not isinstance(row, dict):
                    continue
                moa = str(row.get("mechanismOfAction") or "").strip()
                if moa and moa.lower() not in seen_mechs:
                    seen_mechs.add(moa.lower())
                    mechanisms.append(moa)
                for t in row.get("targets") or []:
                    if isinstance(t, dict) and t.get("approvedSymbol"):
                        sym = str(t["approvedSymbol"]).strip()
                        if sym and sym not in target_symbols:
                            target_symbols.append(sym)

            primary_mech = mechanisms[0] if mechanisms else ""
            primary_target = target_symbols[0] if target_symbols else ""

            indication_rows = (drug.get("indications") or {}).get("rows") or []
            known_drugs: list[KnownDrug] = []
            for row in indication_rows:
                if not isinstance(row, dict):
                    continue
                disease_obj = row.get("disease") or {}
                indication_name = (
                    str(disease_obj.get("name") or "").strip()
                    if isinstance(disease_obj, dict)
                    else ""
                )
                if not indication_name:
                    continue
                known_drugs.append(
                    KnownDrug(
                        name=drug_name,
                        drug_type=drug_type,
                        mechanism=primary_mech,
                        max_phase=_stage_to_phase(row.get("maxClinicalStage")),
                        target=primary_target,
                        indication=indication_name,
                        url=drug_url,
                    )
                )

            known_drugs.sort(
                key=lambda d: (
                    -(d.max_phase if d.max_phase is not None else -1.0),
                    d.indication.lower(),
                )
            )
            return {
                "known_drugs": known_drugs[:25],
                "mechanisms": mechanisms,
            }
        except (SourceError, KeyError, TypeError, ValueError):
            return {"known_drugs": [], "mechanisms": []}

    @staticmethod
    def to_source(
        entity_id: str,
        entity_name: str,
        *,
        entity_type: Literal["disease", "drug"] = "disease",
        targets: list[GeneAssociation] | None = None,
        drugs: list[KnownDrug] | None = None,
        mechanisms: list[str] | None = None,
    ) -> Source:
        """Build a citable Source summarising Open Targets associations for an entity."""
        return to_source(
            entity_id,
            entity_name,
            entity_type=entity_type,
            targets=targets,
            drugs=drugs,
            mechanisms=mechanisms,
        )
