"""Public biomedical data source clients."""

from aims.sources.base import AsyncRateLimiter, DiskCache, HTTPClient, SourceError, truncate_text
from aims.sources.clinicaltrials import (
    ClinicalTrialsClient,
    TrialsSummary,
    normalize_phase,
    parse_trials_json,
    trial_to_source,
)
from aims.sources.drugsfda import DrugsFDAClient
from aims.sources.drugsfda import to_source as drug_approval_to_source
from aims.sources.europepmc import EuropePMCClient
from aims.sources.faers import FAERSClient
from aims.sources.medlineplus import MedlinePlusClient
from aims.sources.medlineplus import to_source as patient_resource_to_source
from aims.sources.nih_reporter import NIHReporterClient
from aims.sources.nih_reporter import to_source as funded_project_to_source
from aims.sources.openalex import OpenAlexClient
from aims.sources.openfda import FDALabel, OpenFDAClient
from aims.sources.opentargets import OpenTargetsClient
from aims.sources.pubchem import PubChemClient, PubChemCompound, structure_image
from aims.sources.pubmed import PubMedClient, parse_pubmed_xml
from aims.sources.wikipedia import WikipediaClient, WikiSummary

__all__ = [
    "AsyncRateLimiter",
    "ClinicalTrialsClient",
    "DiskCache",
    "DrugsFDAClient",
    "EuropePMCClient",
    "FAERSClient",
    "FDALabel",
    "HTTPClient",
    "MedlinePlusClient",
    "NIHReporterClient",
    "OpenAlexClient",
    "OpenFDAClient",
    "OpenTargetsClient",
    "PubChemClient",
    "PubChemCompound",
    "PubMedClient",
    "SourceError",
    "TrialsSummary",
    "WikiSummary",
    "WikipediaClient",
    "drug_approval_to_source",
    "funded_project_to_source",
    "normalize_phase",
    "parse_pubmed_xml",
    "parse_trials_json",
    "patient_resource_to_source",
    "structure_image",
    "trial_to_source",
    "truncate_text",
]
