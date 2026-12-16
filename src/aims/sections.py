"""Declarative section registry for Medical and Research report modes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from aims.config import DEFAULT_CATEGORIES
from aims.models import Mode

SourceStrategy = Literal["pubmed", "trials", "hybrid", "europepmc"]


@dataclass(frozen=True, slots=True)
class SectionSpec:
    """Declarative specification for a report section."""

    key: str
    title: str
    description: str
    modes: tuple[Mode, ...]
    pubmed_query: str | None
    retmax: int
    instruction: str
    categories: tuple[str, ...] | None = None
    source_strategy: SourceStrategy = "pubmed"
    fda_fields: tuple[str, ...] = ()
    use_pubchem: bool = False
    recent_years: int | None = None

    def build_pubmed_query(self, topic: str, *, reference_year: int | None = None) -> str | None:
        """Render the PubMed query string for a given topic."""
        if not self.pubmed_query:
            return None
        clean_topic = topic.replace('"', "").strip()
        year_end = reference_year or datetime.now(UTC).year
        year_start = year_end - (self.recent_years or 3)
        return self.pubmed_query.format(
            topic=clean_topic,
            year_start=year_start,
            year_end=year_end,
        )


MEDICAL_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec(
        key="overview",
        title="Clinical Overview",
        description="High-level epidemiology, pathophysiology, classification, and clinical scope.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (review[pt] OR "systematic review"[pt] OR guideline[pt])',
        retmax=8,
        instruction=(
            "Provide a clear clinical overview of the condition covering epidemiology, "
            "major subtypes or classifications, pathophysiology, and general prognosis "
            "strictly from the supplied sources."
        ),
    ),
    SectionSpec(
        key="symptoms",
        title="Signs & Symptoms",
        description="Typical clinical presentation, early warning signs, and diagnostic clues.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (symptom*[Title/Abstract] OR "clinical presentation"[Title/Abstract] OR signs[Title/Abstract])',
        retmax=8,
        instruction=(
            "Summarize the primary clinical signs, symptoms, and presentation patterns "
            "described in the sources, distinguishing common early features from advanced "
            "or atypical manifestations where supported."
        ),
    ),
    SectionSpec(
        key="diagnosis",
        title="Diagnosis, Screening & Biomarkers",
        description="Diagnostic criteria, screening modalities, imaging, laboratory tests, and clinical biomarkers.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (diagnos*[Title/Abstract] OR screening[Title/Abstract] OR biomarker*[Title/Abstract] OR "diagnostic criteria"[Title/Abstract]) AND (review[pt] OR guideline[pt] OR "systematic review"[pt] OR "meta-analysis"[pt])',
        retmax=8,
        instruction=(
            "Summarize diagnostic criteria, screening tools, imaging or laboratory workups, "
            "and clinically used biomarkers strictly from the supplied sources. Note "
            "sensitivity, specificity, or staging systems only when stated in the sources."
        ),
    ),
    SectionSpec(
        key="typical_causes",
        title="Typical Causes & Risk Factors",
        description="Well-established etiologies, environmental exposures, and primary risk factors.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (etiology[Title/Abstract] OR "risk factor*"[Title/Abstract] OR pathogenesis[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt])',
        retmax=8,
        instruction=(
            "Identify the well-established causes and primary risk factors supported by "
            "the retrieved literature. Note effect magnitudes or causal mechanisms only when "
            "stated in the sources."
        ),
    ),
    SectionSpec(
        key="non_typical_causes",
        title="Non-Typical & Emerging Causes",
        description="Less-established, uncommon, or actively investigated etiological hypotheses.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (unusual[Title/Abstract] OR rare[Title/Abstract] OR emerging[Title/Abstract] OR microbiome[Title/Abstract] OR environmental[Title/Abstract]) AND (etiology[Title/Abstract] OR cause*[Title/Abstract] OR risk[Title/Abstract])',
        retmax=8,
        instruction=(
            "Identify uncommon, secondary, or less-established hypothesized causes and risk "
            "factors discussed in the sources. Clearly distinguish emerging or speculative "
            "associations from confirmed causation."
        ),
    ),
    SectionSpec(
        key="known_genetic_markers",
        title="Known Genetic Markers",
        description="Established susceptibility genes, driver mutations, and clinically actionable biomarkers.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (genetic*[Title/Abstract] OR mutation*[Title/Abstract] OR biomarker*[Title/Abstract] OR polymorphism*[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR guideline[pt])',
        retmax=8,
        instruction=(
            "Summarize well-established genetic markers, driver mutations, hereditary variants, "
            "or validated molecular biomarkers for this condition as reported in the sources."
        ),
    ),
    SectionSpec(
        key="speculative_genetic_markers",
        title="Speculative & Investigational Genetic Markers",
        description="Candidate loci, GWAS signals, polygenic markers, and early-stage molecular candidates.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("candidate gene"[Title/Abstract] OR GWAS[Title/Abstract] OR "novel biomarker"[Title/Abstract] OR epigenet*[Title/Abstract] OR lncRNA[Title/Abstract] OR miRNA[Title/Abstract])',
        retmax=8,
        instruction=(
            "Summarize preliminary, candidate, or investigational genetic and epigenetic "
            "markers from the retrieved sources. Grade evidence honestly as emerging or "
            "speculative where clinical validation is incomplete."
        ),
    ),
    SectionSpec(
        key="symptomatic_treatments",
        title="Symptomatic Treatments",
        description="Interventions aimed at relieving symptoms, improving quality of life, and supportive care.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("symptom management"[Title/Abstract] OR palliative[Title/Abstract] OR supportive[Title/Abstract] OR "quality of life"[Title/Abstract] OR therapy[Title/Abstract]) AND (review[pt] OR "randomized controlled trial"[pt] OR "meta-analysis"[pt])',
        retmax=10,
        categories=DEFAULT_CATEGORIES,
        instruction=(
            "Synthesize symptomatic and supportive treatments for this condition across the "
            "enabled categories. Tag each finding's `category` with one of the enabled "
            "categories. Only include categories supported by the sources; if a category "
            "(such as homeopathic or alternative) lacks controlled evidence in the sources, "
            "either omit it or explicitly grade it as 'insufficient' if discussed."
        ),
    ),
    SectionSpec(
        key="curative_treatments",
        title="Curative & Disease-Modifying Treatments",
        description="Standard-of-care, disease-modifying, surgical, targeted, and curative interventions.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (treatment[Title/Abstract] OR curative[Title/Abstract] OR surgery[Title/Abstract] OR chemotherapy[Title/Abstract] OR immunotherapy[Title/Abstract] OR "gene therapy"[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR "randomized controlled trial"[pt] OR guideline[pt])',
        retmax=10,
        categories=DEFAULT_CATEGORIES,
        instruction=(
            "Synthesize curative and disease-modifying treatments across the enabled "
            "categories. Tag each finding's `category` with one of the enabled categories. "
            "Distinguish proven curative or survival-extending therapies from investigational "
            "or unsupported claims, and omit categories with no supporting sources."
        ),
    ),
    SectionSpec(
        key="preventative_measures",
        title="Preventative Measures",
        description="Primary and secondary prevention, screening, lifestyle, chemoprevention, and risk reduction.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (prevention[Title/Abstract] OR screening[Title/Abstract] OR prophylaxis[Title/Abstract] OR "risk reduction"[Title/Abstract] OR nutrition*[Title/Abstract] OR vitamin*[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR guideline[pt])',
        retmax=10,
        categories=DEFAULT_CATEGORIES,
        instruction=(
            "Synthesize preventative measures, screening recommendations, and risk-reduction "
            "strategies across the enabled categories. Tag each finding's `category` with one "
            "of the enabled categories. Grade nutritional, vitamin, alternative, or homeopathic "
            "claims strictly according to the controlled evidence present in the sources."
        ),
    ),
    SectionSpec(
        key="guidelines_reviews",
        title="Guidelines & Systematic Reviews",
        description="Clinical practice guidelines, systematic reviews, and meta-analyses from the last 6 years.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("practice guideline"[pt] OR guideline[pt] OR "systematic review"[pt] OR "meta-analysis"[pt]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=6,
        instruction=(
            "Summarize consensus recommendations from clinical practice guidelines and pooled "
            "conclusions from systematic reviews and meta-analyses strictly from the supplied "
            "sources. Note the issuing body or pooled study scope when stated."
        ),
    ),
    SectionSpec(
        key="recent_research",
        title="Recent Research (Last 3 Years)",
        description="Recent reviews, meta-analyses, and randomized controlled trials published in the past ~3 years.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR "randomized controlled trial"[pt]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=3,
        instruction=(
            "Highlight notable recent advances, clinical trial outcomes, meta-analyses, and "
            "evolving guidelines from the last three years based strictly on the provided sources."
        ),
    ),
    SectionSpec(
        key="breakthroughs",
        title="Breakthroughs & Late-Stage Results",
        description="Phase II/III clinical trials and randomized controlled trial results from the last 2 years.",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("clinical trial, phase iii"[pt] OR "clinical trial, phase ii"[pt] OR "randomized controlled trial"[pt]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=2,
        instruction=(
            "Summarize late-stage clinical trial and randomized controlled trial outcomes "
            "strictly from the supplied sources. Always state the study phase and design, "
            "note when evidence is early or preliminary, and NEVER call any intervention a "
            "'cure' unless a cited source explicitly uses that term."
        ),
    ),
    SectionSpec(
        key="emerging_therapies",
        title="Emerging & Experimental Therapies",
        description="Gene/cell therapies, CRISPR, biologics, RNA-based modalities, immunotherapy, and drug repurposing (last 5 years).",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("gene therapy"[Title/Abstract] OR "cell therapy"[Title/Abstract] OR CRISPR[Title/Abstract] OR "monoclonal antibody"[Title/Abstract] OR "RNA interference"[Title/Abstract] OR mRNA[Title/Abstract] OR immunotherapy[Title/Abstract] OR "novel therapy"[Title/Abstract] OR "drug repurposing"[Title/Abstract]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=5,
        instruction=(
            "Summarize emerging and experimental therapeutic approaches strictly from the "
            "supplied sources. Always state the study phase and design (e.g., preclinical, "
            "Phase 1/2, Phase 3), explicitly note when evidence is early, and NEVER call any "
            "therapy a 'cure' unless a cited source explicitly says so."
        ),
    ),
    SectionSpec(
        key="living_with",
        title="Living With It: Self-Management & Quality of Life",
        description="Self-management, quality of life, patient education, rehabilitation, diet, and exercise (last 8 years).",
        modes=(Mode.medical,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("self-management"[Title/Abstract] OR "quality of life"[Title/Abstract] OR "patient education"[Title/Abstract] OR rehabilitation[Title/Abstract] OR diet[Title/Abstract] OR exercise[Title/Abstract]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=8,
        instruction=(
            "Summarize evidence-based self-management strategies, rehabilitation approaches, "
            "patient education, diet, exercise, and quality-of-life findings strictly from "
            "the supplied sources. Do not give individualized medical advice."
        ),
    ),
    SectionSpec(
        key="landmark_studies",
        title="Landmark & Most-Cited Studies",
        description="Highly cited foundational studies and landmark papers retrieved from Europe PMC.",
        modes=(Mode.medical,),
        pubmed_query=None,
        retmax=8,
        source_strategy="europepmc",
        instruction=(
            "Explain what each highly cited study established and why it matters in the field. "
            "Explicitly mention citation counts where provided in the sources."
        ),
    ),
    SectionSpec(
        key="preprints",
        title="Preprints (Not Peer Reviewed)",
        description="Recent non-peer-reviewed preprints from Europe PMC (e.g., medRxiv, bioRxiv).",
        modes=(Mode.medical,),
        pubmed_query=None,
        retmax=8,
        source_strategy="europepmc",
        instruction=(
            "Summarize these recent preprints cautiously and explicitly state that they are not "
            "peer reviewed. Every finding's evidence_level MUST be 'speculative' or 'insufficient' "
            "(never 'established' or 'emerging')."
        ),
    ),
    SectionSpec(
        key="clinical_trials",
        title="Clinical Trials",
        description="Registered interventional and observational studies retrieved from ClinicalTrials.gov.",
        modes=(Mode.medical,),
        pubmed_query=None,
        retmax=10,
        source_strategy="trials",
        instruction="Direct structured listing of registered ClinicalTrials.gov studies.",
    ),
)

RESEARCH_SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec(
        key="overview",
        title="Overview & Identity",
        description="Chemical/biological identity, classification, structural properties, and general summary.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (review[pt] OR "systematic review"[pt])',
        retmax=6,
        source_strategy="hybrid",
        fda_fields=("indications_and_usage", "mechanism_of_action"),
        use_pubchem=True,
        instruction=(
            "Summarize the identity, pharmacological or biochemical class, key chemical "
            "properties (if provided via PubChem), and overarching biomedical relevance "
            "from the supplied sources."
        ),
    ),
    SectionSpec(
        key="mechanism_of_action",
        title="Mechanism of Action",
        description="Molecular targets, signaling pathways, pharmacokinetics, and pharmacodynamics.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("mechanism of action"[Title/Abstract] OR pharmacology[Title/Abstract] OR pathway[Title/Abstract] OR receptor[Title/Abstract])',
        retmax=8,
        source_strategy="hybrid",
        fda_fields=("mechanism_of_action", "clinical_pharmacology"),
        instruction=(
            "Explain the established and proposed mechanisms of action, molecular targets, "
            "and pharmacokinetic/pharmacodynamic characteristics supported by the sources."
        ),
    ),
    SectionSpec(
        key="established_uses",
        title="Established Clinical & Scientific Uses",
        description="FDA-approved indications, guideline-backed uses, and well-validated applications.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (indication*[Title/Abstract] OR efficacy[Title/Abstract] OR "standard of care"[Title/Abstract] OR therapeutic[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR guideline[pt])',
        retmax=8,
        source_strategy="hybrid",
        fda_fields=("indications_and_usage",),
        instruction=(
            "Summarize approved indications and well-established clinical or research uses "
            "supported by FDA labeling and high-level literature in the provided sources."
        ),
    ),
    SectionSpec(
        key="speculative_uses",
        title="Speculative & Investigational Uses",
        description="Off-label hypotheses, drug repurposing, preclinical signals, and exploratory studies.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (repurpos*[Title/Abstract] OR investigational[Title/Abstract] OR "off-label"[Title/Abstract] OR preclinical[Title/Abstract] OR novel[Title/Abstract])',
        retmax=8,
        instruction=(
            "Summarize investigational, off-label, or preclinical uses discussed in the "
            "sources. Explicitly grade evidence strength as emerging, speculative, or "
            "insufficient and note when evidence is limited to animal or in vitro models."
        ),
    ),
    SectionSpec(
        key="dosage_administration",
        title="Dosage & Administration",
        description="Labeled dosing schedules, routes of administration, titration, and renal/hepatic adjustments.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (dosage[Title/Abstract] OR dosing[Title/Abstract] OR administration[Title/Abstract] OR pharmacokinetics[Title/Abstract])',
        retmax=6,
        source_strategy="hybrid",
        fda_fields=("dosage_and_administration",),
        instruction=(
            "Summarize reference dosing regimens, administration routes, and special "
            "population adjustments reported in the FDA label and peer-reviewed sources. "
            "Do not give individualized patient dosing advice."
        ),
    ),
    SectionSpec(
        key="pharmacokinetics",
        title="Pharmacokinetics & Special Populations",
        description="ADME, pharmacokinetics, pregnancy/lactation, renal or hepatic impairment, pediatric, and geriatric considerations.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (pharmacokinetics[Title/Abstract] OR pregnancy[Title/Abstract] OR "renal impairment"[Title/Abstract] OR "hepatic impairment"[Title/Abstract] OR pediatric[Title/Abstract] OR elderly[Title/Abstract])',
        retmax=8,
        instruction=(
            "Summarize pharmacokinetic parameters (absorption, distribution, metabolism, "
            "excretion) and special-population considerations (pregnancy, renal/hepatic "
            "impairment, pediatric, and elderly patients) strictly from the supplied sources. "
            "Do not give individualized patient dosing advice."
        ),
    ),
    SectionSpec(
        key="toxicity",
        title="Toxicity & Safety Profile",
        description="Preclinical/clinical toxicity, LD50 values where stated, boxed warnings, and organ-specific risks.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (toxicity[Title/Abstract] OR LD50[Title/Abstract] OR hepatotoxicity[Title/Abstract] OR nephrotoxicity[Title/Abstract] OR "boxed warning"[Title/Abstract])',
        retmax=8,
        source_strategy="hybrid",
        fda_fields=("boxed_warning", "warnings", "warnings_and_cautions"),
        instruction=(
            "Summarize known acute and chronic toxicities, boxed warnings, major organ "
            "risks, and LD50 figures ONLY where explicitly stated in the provided sources."
        ),
    ),
    SectionSpec(
        key="overdose_poison_control",
        title="Overdose & Poison-Control Information",
        description="Overdose manifestations, acute management principles, antidotes, and emergency considerations.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (overdose[Title/Abstract] OR poisoning[Title/Abstract] OR intoxication[Title/Abstract] OR antidote[Title/Abstract])',
        retmax=6,
        source_strategy="hybrid",
        fda_fields=("overdosage",),
        instruction=(
            "Summarize documented signs of overdose, acute toxicity mechanisms, and "
            "reference overdose management principles from FDA labeling and toxicology "
            "sources. Remind readers that emergency care requires local poison control or "
            "emergency medical services."
        ),
    ),
    SectionSpec(
        key="interactions",
        title="Drug & Biological Interactions",
        description="Clinically relevant drug-drug, food, metabolic (CYP/transporter), and contraindication interactions.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("drug interaction*"[Title/Abstract] OR contraindication*[Title/Abstract] OR CYP*[Title/Abstract] OR interaction*[Title/Abstract])',
        retmax=8,
        source_strategy="hybrid",
        fda_fields=("drug_interactions", "contraindications"),
        instruction=(
            "Summarize key drug-drug, metabolic, food, or physiological interactions and "
            "contraindications reported in the FDA label and literature sources."
        ),
    ),
    SectionSpec(
        key="adverse_effects",
        title="Adverse Effects",
        description="Common and serious adverse reactions observed in clinical trials and post-marketing surveillance.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("adverse effect*"[Title/Abstract] OR "adverse reaction*"[Title/Abstract] OR "side effect*"[Title/Abstract] OR safety[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR "randomized controlled trial"[pt])',
        retmax=8,
        source_strategy="hybrid",
        fda_fields=("adverse_reactions", "warnings"),
        instruction=(
            "Summarize common and serious adverse reactions documented in the FDA label "
            "and peer-reviewed safety studies."
        ),
    ),
    SectionSpec(
        key="guidelines_reviews",
        title="Guidelines & Systematic Reviews",
        description="Clinical practice guidelines, systematic reviews, and meta-analyses from the last 6 years.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("practice guideline"[pt] OR guideline[pt] OR "systematic review"[pt] OR "meta-analysis"[pt]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=6,
        instruction=(
            "Summarize consensus recommendations from clinical practice guidelines and pooled "
            "conclusions from systematic reviews and meta-analyses strictly from the supplied "
            "sources. Note the issuing body or pooled study scope when stated."
        ),
    ),
    SectionSpec(
        key="recent_research",
        title="Recent Research (Last 3 Years)",
        description="Recent reviews, meta-analyses, and randomized controlled trials published in the past ~3 years.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND (review[pt] OR "meta-analysis"[pt] OR "randomized controlled trial"[pt]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=3,
        instruction=(
            "Summarize notable recent findings from reviews, meta-analyses, and clinical "
            "trials published within the last three years strictly from the supplied sources."
        ),
    ),
    SectionSpec(
        key="breakthroughs",
        title="New Indications & Late-Stage Results",
        description="Phase II/III clinical trials and randomized controlled trial results from the last 3 years.",
        modes=(Mode.research,),
        pubmed_query='("{topic}"[Title/Abstract]) AND ("clinical trial, phase iii"[pt] OR "clinical trial, phase ii"[pt] OR "randomized controlled trial"[pt]) AND ({year_start}:{year_end}[dp])',
        retmax=8,
        recent_years=3,
        instruction=(
            "Summarize new indications and late-stage clinical trial or randomized controlled "
            "trial outcomes strictly from the supplied sources. Always state the study phase "
            "and design, note when evidence is early or preliminary, and NEVER call any "
            "intervention a 'cure' unless a cited source explicitly uses that term."
        ),
    ),
    SectionSpec(
        key="landmark_studies",
        title="Landmark & Most-Cited Studies",
        description="Highly cited foundational studies and landmark papers retrieved from Europe PMC.",
        modes=(Mode.research,),
        pubmed_query=None,
        retmax=8,
        source_strategy="europepmc",
        instruction=(
            "Explain what each highly cited study established and why it matters in the field. "
            "Explicitly mention citation counts where provided in the sources."
        ),
    ),
    SectionSpec(
        key="preprints",
        title="Preprints (Not Peer Reviewed)",
        description="Recent non-peer-reviewed preprints from Europe PMC (e.g., medRxiv, bioRxiv).",
        modes=(Mode.research,),
        pubmed_query=None,
        retmax=8,
        source_strategy="europepmc",
        instruction=(
            "Summarize these recent preprints cautiously and explicitly state that they are not "
            "peer reviewed. Every finding's evidence_level MUST be 'speculative' or 'insufficient' "
            "(never 'established' or 'emerging')."
        ),
    ),
    SectionSpec(
        key="clinical_trials",
        title="Clinical Trials",
        description="Registered interventional studies evaluating this agent on ClinicalTrials.gov.",
        modes=(Mode.research,),
        pubmed_query=None,
        retmax=10,
        source_strategy="trials",
        instruction="Direct structured listing of registered ClinicalTrials.gov studies.",
    ),
)


def get_sections_for_mode(
    mode: Mode,
    *,
    include: list[str] | None = None,
    skip: list[str] | None = None,
) -> list[SectionSpec]:
    """Return ordered SectionSpecs for the given mode, applying include/skip filters."""
    specs = list(MEDICAL_SECTIONS if mode == Mode.medical else RESEARCH_SECTIONS)
    if include:
        include_set = {s.strip().lower() for s in include if s.strip()}
        specs = [spec for spec in specs if spec.key in include_set]
    if skip:
        skip_set = {s.strip().lower() for s in skip if s.strip()}
        specs = [spec for spec in specs if spec.key not in skip_set]
    return specs


def all_section_keys(mode: Mode) -> list[str]:
    """Return all valid section keys for a given mode."""
    return [spec.key for spec in get_sections_for_mode(mode)]
