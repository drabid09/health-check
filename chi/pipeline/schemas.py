"""Structured outputs for the analytical stages.

Every analytical claim is a Finding. A Finding must say what it rests on:

  evidence        cites at least one item in the evidence library (E-refs)
  recorded_input  restates something a person recorded for this investigation (F-refs)
  ai_hypothesis   the model's own inference; not a finding until validated

pipeline/verify.py checks the citations after generation and downgrades any
Finding whose basis is not actually supported by the refs it gives.
"""
from typing import List, Literal

from pydantic import BaseModel

Confidence = Literal["high", "moderate", "low", "unknown"]
Rating = Literal["high", "moderate", "low", "unknown"]


class Finding(BaseModel):
    statement: str
    basis: Literal["evidence", "recorded_input", "ai_hypothesis"]
    refs: List[str]            # "E12" for evidence, "F7" for recorded facts; empty for an ai_hypothesis
    confidence: Confidence
    caveat: str                # limits, alternative readings; empty string if none


class Gap(BaseModel):
    gap: str                   # what is not known
    why_it_matters: str
    suggested_method: str      # e.g. focus group discussion, household survey, facility record review


# ---- 1. Community profile
class CommunityProfileAnalysis(BaseModel):
    summary: str
    key_characteristics: List[Finding]
    vulnerable_groups: List[Finding]
    assumptions_to_avoid: List[str]     # inferences the recorded facts do not license
    critical_gaps: List[Gap]


# ---- 2. Problem validation
class QuestionAnswer(BaseModel):
    question: str
    answer: Finding


class TrendAssessment(BaseModel):
    direction: Literal["increasing", "decreasing", "stable", "unknown"]
    geographic_level: Literal["community", "municipality", "district", "province", "national", "unknown"]
    assessment: Finding


class ProblemValidationAnalysis(BaseModel):
    restated_problem: str
    answers: List[QuestionAnswer]
    supporting_evidence: List[Finding]
    contradicting_evidence: List[Finding]
    alternative_explanations: List[Finding]
    trend: TrendAssessment
    proposed_verdict: Literal["insufficient_evidence", "plausible_unconfirmed", "supported", "contradicted"]
    verdict_rationale: str
    data_needed: List[Gap]


# ---- 3. Needs assessment
class Need(BaseModel):
    need_type: Literal["observed", "expressed", "felt", "normative", "comparative", "underlying"]
    need: Finding


class BarrierHypothesis(BaseModel):
    barrier: str
    category: str              # e.g. distance, cost, service availability, decision-making, trust, language
    reasoning: Finding
    how_to_validate: str


class NeedsAnalysis(BaseModel):
    summary: str
    needs: List[Need]
    discrepancies: List[Finding]              # where need types disagree with each other
    symptom_or_cause: List[Finding]           # where the reported problem may be a symptom of something deeper
    barrier_hypotheses: List[BarrierHypothesis]
    institutional_vs_community: List[Finding]
    field_research: List[Gap]


# ---- 4. Contextual analysis
class HistoricalAssessment(BaseModel):
    project: str
    assessment: Finding
    lesson_for_this_investigation: str


class RootCauses(BaseModel):
    direct_causes: List[Finding]
    contributing_factors: List[Finding]
    structural_causes: List[Finding]
    systemic_barriers: List[Finding]
    possible_intervention_points: List[Finding]


class ContextAnalysis(BaseModel):
    summary: str
    sociocultural: List[Finding]
    behavioural: List[Finding]
    governance_and_policy: List[Finding]
    economic: List[Finding]
    environmental_and_geographic: List[Finding]
    health_system: List[Finding]
    historical_review: List[HistoricalAssessment]
    duplication_risks: List[Finding]
    root_causes: RootCauses
    interactions: List[Finding]               # how the dimensions act on each other
    causation_caveats: List[str]              # where an association must not be read as a cause
    validation_needed: List[Gap]


# ---- 5. Evidence review
class EvidenceAppraisal(BaseModel):
    ref: str                                  # the E-ref being appraised
    study_design: str
    applicability: Rating                     # to this specific community
    applicability_note: str
    key_finding: Finding


class EvidenceReview(BaseModel):
    summary: str
    appraisals: List[EvidenceAppraisal]
    synthesis: List[Finding]
    conflicting_evidence: List[Finding]
    national_context: List[Finding]           # what national series show, stated as national
    evidence_gaps: List[Gap]


# ---- 6. Intervention curation
class CriterionRating(BaseModel):
    criterion: str
    rating: Rating
    rationale: str


class Intervention(BaseModel):
    name: str
    approach: Literal["primary_prevention", "secondary_prevention", "tertiary_prevention", "health_promotion",
                      "service_delivery", "system_strengthening", "further_research"]
    problem_addressed: str
    cause_targeted: Finding
    supporting_evidence: List[Finding]
    expected_benefit: str
    target_population: str
    cultural_considerations: str
    sociological_considerations: str
    economic_implications: str
    implementation_requirements: str
    partners_and_resources: str
    unintended_consequences: str
    risks_and_limitations: str
    sustainability: str
    adaptation_for_this_community: str        # what must differ here from a generic version, and why
    why_it_may_work_here: str
    why_it_may_not_work_here: str
    monitoring_indicators: List[str]
    evaluation_approach: str
    ratings: List[CriterionRating]


class InterventionCuration(BaseModel):
    summary: str
    readiness_statement: str                  # whether the analysis so far supports acting at all
    alternatives: List[Intervention]
    comparison: str
    options_considered_and_set_aside: List[Finding]
    assumptions: List[str]
    required_before_implementation: List[Gap]


# ---- 7. Evaluation
class Indicator(BaseModel):
    indicator_type: Literal["baseline", "input", "process", "output", "outcome", "impact", "equity", "cost"]
    indicator: str
    definition: str
    data_source: str
    frequency: str
    baseline_status: str                      # cite an E/F ref if a baseline exists, else "to be collected"
    linked_to: str                            # intervention or cause it measures


class EvaluationDesign(BaseModel):
    design: str
    why_appropriate: str
    feasibility: str
    ethical_considerations: str


class EvaluationFramework(BaseModel):
    summary: str
    indicators: List[Indicator]
    evaluation_designs: List[EvaluationDesign]
    community_feedback: List[str]
    learning_and_adaptation: List[str]
    threats_to_validity: List[str]


# ---- Reference library question answering
class ReferenceAnswer(BaseModel):
    answer: List[Finding]
    not_answerable_from_sources: List[str]


# ---- Problem analysis (asked from the website)
class Perspective(BaseModel):
    perspective: Literal["epidemiological", "sociocultural", "behavioural", "economic", "governance_and_policy", "health_system",
                         "environmental_and_geographic", "historical"]
    findings: List[Finding]


class Elsewhere(BaseModel):
    country: str
    what_was_seen: Finding
    what_was_done: Finding
    would_it_transfer: str                    # what differs between that setting and this one


class Action(BaseModel):
    action: str
    approach: Literal["find_out_first", "primary_prevention", "secondary_prevention", "tertiary_prevention", "health_promotion",
                      "service_delivery", "system_strengthening"]
    why: Finding
    how: List[str]                            # concrete steps, in order
    who: str
    prerequisites: str
    risks: str
    how_you_would_know: str                   # the first measurable sign that it is working


class ProblemAnalysis(BaseModel):
    headline: str
    is_it_a_problem: List[Finding]
    who_is_affected: List[Finding]
    perspectives: List[Perspective]
    seen_elsewhere: List[Elsewhere]
    what_to_do: List[Action]
    find_out_first: List[Gap]
    cautions: List[str]


# ---- Planning a search for missing data
class GapPlan(BaseModel):
    pubmed_queries: List[str]
    indicator_terms: List[str]
    needs_people: List[str]
