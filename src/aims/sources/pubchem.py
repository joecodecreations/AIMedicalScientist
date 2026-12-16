"""PubChem PUG REST async client for compound properties and descriptions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from aims.models import ReportImage, Source
from aims.sources.base import AsyncRateLimiter, HTTPClient, truncate_text

PUBCHEM_BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name"
PUBCHEM_PROPS = "MolecularFormula,MolecularWeight,IUPACName,CanonicalSMILES"


@dataclass(slots=True)
class PubChemCompound:
    """Structured compound metadata retrieved from PubChem."""

    cid: int
    name: str
    formula: str | None = None
    weight: str | None = None
    iupac_name: str | None = None
    smiles: str | None = None
    description: str | None = None

    @property
    def url(self) -> str:
        return f"https://pubchem.ncbi.nlm.nih.gov/compound/{self.cid}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "cid": self.cid,
            "name": self.name,
            "formula": self.formula,
            "weight": self.weight,
            "iupac_name": self.iupac_name,
            "smiles": self.smiles,
            "description": self.description,
            "url": self.url,
        }

    def to_source(self) -> Source:
        parts = []
        if self.formula:
            parts.append(f"Molecular Formula: {self.formula}")
        if self.weight:
            parts.append(f"Molecular Weight: {self.weight} g/mol")
        if self.iupac_name:
            parts.append(f"IUPAC Name: {self.iupac_name}")
        if self.smiles:
            parts.append(f"Canonical SMILES: {self.smiles}")
        if self.description:
            parts.append(self.description)
        return Source(
            id=f"PUBCHEM:{self.cid}",
            kind="pubchem",
            title=f"PubChem Compound Summary: {self.name} (CID {self.cid})",
            url=self.url,
            journal="NCBI PubChem",
            snippet=truncate_text(" | ".join(parts), max_chars=1500),
            publication_types=["Chemical Database Record"],
        )

    def structure_image(self) -> ReportImage:
        """Return a ReportImage pointing to the PubChem 2D structure PNG for this compound."""
        return structure_image(self.cid, self.name)


def structure_image(cid: int, name: str) -> ReportImage:
    """Build a ReportImage for a PubChem compound's 2D chemical structure PNG."""
    clean_name = name.strip() or f"CID {cid}"
    return ReportImage(
        id=f"pubchem-cid-{cid}",
        kind="pubchem_structure",
        title=f"{clean_name} chemical structure",
        caption=f"2D chemical structure of {clean_name} (PubChem CID {cid})",
        credit="PubChem / NCBI",
        license="Public domain (PubChem / NCBI)",
        license_url="https://www.ncbi.nlm.nih.gov/home/about/policies/",
        source_url=f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
        remote_url=f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/PNG?image_size=large",
        mime="image/png",
        role="hero",
    )


def parse_pubchem_responses(
    name: str,
    props_json: dict[str, Any] | None,
    desc_json: dict[str, Any] | None = None,
) -> PubChemCompound | None:
    """Parse PubChem property and description JSON payloads."""
    if not isinstance(props_json, dict):
        return None
    props_list = (props_json.get("PropertyTable") or {}).get("Properties") or []
    if not props_list:
        return None
    prop = props_list[0]
    cid = prop.get("CID")
    if cid is None:
        return None

    smiles = (
        prop.get("CanonicalSMILES")
        or prop.get("ConnectivitySMILES")
        or prop.get("SMILES")
        or prop.get("IsomericSMILES")
    )
    weight_raw = prop.get("MolecularWeight")
    weight = str(weight_raw) if weight_raw is not None else None

    description: str | None = None
    if isinstance(desc_json, dict):
        infos = (desc_json.get("InformationList") or {}).get("Information") or []
        descs = [
            str(item.get("Description")).strip()
            for item in infos
            if isinstance(item, dict) and item.get("Description")
        ]
        if descs:
            description = truncate_text(" ".join(descs[:2]), max_chars=1000)

    return PubChemCompound(
        cid=int(cid),
        name=name,
        formula=prop.get("MolecularFormula"),
        weight=weight,
        iupac_name=prop.get("IUPACName"),
        smiles=smiles,
        description=description,
    )


class PubChemClient:
    """Async client for PubChem PUG REST API."""

    def __init__(
        self,
        http: HTTPClient,
        *,
        rate_limiter: AsyncRateLimiter | None = None,
    ) -> None:
        self.http = http
        self.rate_limiter = rate_limiter or AsyncRateLimiter(4.0)

    async def fetch_compound(self, name: str) -> PubChemCompound | None:
        """Fetch compound properties and description by name. Returns None on 404."""
        clean = name.strip()
        if not clean:
            return None
        encoded = quote(clean, safe="")
        props_url = f"{PUBCHEM_BASE}/{encoded}/property/{PUBCHEM_PROPS}/JSON"
        props_json = await self.http.get_json(
            props_url,
            rate_limiter=self.rate_limiter,
            allow_404=True,
        )
        if not props_json:
            return None

        desc_url = f"{PUBCHEM_BASE}/{encoded}/description/JSON"
        desc_json = await self.http.get_json(
            desc_url,
            rate_limiter=self.rate_limiter,
            allow_404=True,
        )
        return parse_pubchem_responses(clean, props_json, desc_json)

    async def ping(self) -> bool:
        """Check live connectivity to PubChem PUG REST."""
        props_url = f"{PUBCHEM_BASE}/metformin/property/{PUBCHEM_PROPS}/JSON"
        data = await self.http.get_json(
            props_url,
            rate_limiter=self.rate_limiter,
            allow_404=True,
            use_cache=False,
        )
        return isinstance(data, dict) and "PropertyTable" in data
