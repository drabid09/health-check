"""The seven-stage pipeline and what a person records for each stage.

A slot is a prompt for one kind of recorded fact. Slots guide data entry; none
is mandatory, and an empty slot is reported as a gap rather than filled in.
"""
from collections import OrderedDict

from . import schemas


class Stage:
    def __init__(self, key, title, question, slots, schema, intro):
        self.key, self.title, self.question, self.slots, self.schema, self.intro = key, title, question, slots, schema, intro

    @property
    def slot_labels(self):
        return OrderedDict((k, label) for k, label, _ in self.slots)


PROFILE_SLOTS = [
    ("geography", "Geography and boundaries", "Location, terrain, distance and travel time to services"),
    ("demographics", "Population and demographics", "Population size, age and sex distribution, household size"),
    ("socioeconomic", "Socioeconomic conditions", "Income, poverty, assets, food security"),
    ("education", "Education and literacy", "Schooling, literacy by sex and age"),
    ("livelihoods", "Employment and livelihoods", "Main occupations, seasonality"),
    ("migration", "Migration", "Labour migration, seasonal movement, who is absent"),
    ("health_access", "Healthcare access", "Nearest facilities, travel time, cost, opening hours"),
    ("health_infrastructure", "Health infrastructure and workforce", "Facilities, staffing, supplies, outreach"),
    ("culture", "Cultural practices and norms", "Only what has been documented or said by the community"),
    ("language", "Languages and communication", "Languages spoken, literacy in each, trusted channels"),
    ("institutions", "Community institutions", "Groups, committees, religious or social institutions where relevant and voluntarily documented"),
    ("governance", "Local governance", "Ward and municipal structures, health committees"),
    ("environment", "Environment", "Water, sanitation, housing, air quality, hazards, climate"),
    ("vulnerable_groups", "Vulnerable and underserved groups", "Who is likely to be missed, and how you know"),
]

VALIDATION_SLOTS = [
    ("what", "What exactly is the reported problem?", "A precise description, in the reporter's terms"),
    ("identified_by", "Who identified it?", "Institution, health worker, community members, an outside organisation"),
    ("who_affected", "Who is experiencing it?", "Groups affected, by age, sex, location, occupation"),
    ("how_widespread", "How widespread is it?", "Counts, proportions, coverage, with the denominator"),
    ("frequency", "How frequently does it occur?", "Incidence, seasonality, recurrence"),
    ("severity", "How severe is it?", "Morbidity, mortality, disability, cost to households"),
    ("measured_evidence", "What measurable evidence exists?", "Facility records, surveys, surveillance, studies"),
    ("systemic", "Isolated incident or systemic?", "One event, a cluster, or a persistent pattern"),
    ("trend", "Increasing, decreasing or stable?", "Over what period, from what source"),
    ("contradicting", "What contradicts the initial assumption?", "Anything suggesting the problem is smaller, different or absent"),
]

NEEDS_SLOTS = [
    ("observed", "Observed needs", "Problems visible to institutions and stakeholders"),
    ("expressed", "Expressed needs", "What people actively seek help for: service use, requests, complaints"),
    ("felt", "Felt needs and community perceptions", "What community members themselves say they need"),
    ("normative", "Normative needs", "Gaps against a standard, guideline or benchmark"),
    ("comparative", "Comparative needs", "Gaps against similar communities or groups"),
    ("barriers", "Known access barriers", "Distance, cost, availability, decision-making, trust, language, past experience"),
    ("community_priorities", "Community priorities", "What the community ranks as important, and how that was learned"),
    ("institutional_priorities", "Institutional priorities", "What government, NGOs or funders prioritise here"),
]

CONTEXT_SLOTS = [
    ("history", "Previous interventions", "Programmes, projects and campaigns tried here in the last ten years or more, including failed and discontinued ones. If you searched and found none, record that and where you looked."),
    ("sociocultural", "Sociocultural factors", "Family structure, gender dynamics, trust, stigma, health-seeking behaviour, as documented"),
    ("behavioural", "Behavioural factors", "Practices and motivations relevant to the problem"),
    ("governance", "Policy and governance", "National, provincial and municipal policies, programmes, budgets, implementation gaps"),
    ("economic", "Economic factors", "Household costs, financing, resource allocation"),
    ("environmental", "Environmental and geographic factors", "Season, terrain, water, housing, hazards"),
    ("health_system", "Health system factors", "Service delivery, workforce, supplies, information, financing, leadership"),
    ("current_events", "Recent developments", "Outbreaks, policy announcements, service disruptions, with date and source"),
    ("stakeholders", "Stakeholders", "Who has influence or interest, and their stated positions"),
]

EVIDENCE_SLOTS = [
    ("search_focus", "Search focus", "Extra terms to search the reference corpus for, e.g. specific conditions, exposures or interventions"),
]

INTERVENTION_SLOTS = [
    ("candidate", "Candidate interventions", "Ideas already proposed by the community, government or partners"),
    ("constraints", "Resources and constraints", "Budget, staff, timeframe, partners available"),
    ("community_preferences", "Community preferences", "What the community has said it would accept or reject"),
]

EVALUATION_SLOTS = [
    ("baseline", "Baseline values", "Measured starting values, with date and source"),
    ("data_systems", "Existing data systems", "HMIS/DHIS2 reporting, registers, surveys already running"),
    ("me_resources", "Monitoring and evaluation resources", "People, budget and skills available for M&E"),
]

STAGES = OrderedDict((s.key, s) for s in [
    Stage("community_profile", "Community Profile", "Who is this community, and what is actually known about it?",
          PROFILE_SLOTS, schemas.CommunityProfileAnalysis,
          "Record what is known about the community and how it is known. Leave unknowns empty or record them as missing; they are reported as gaps."),
    Stage("problem_validation", "Problem Validation", "Is the reported concern a genuine public health problem here?",
          VALIDATION_SLOTS, schemas.ProblemValidationAnalysis,
          "The concern as reported is treated as a claim. A problem is only marked as supported when measured evidence at community, municipality or district level backs it."),
    Stage("needs_assessment", "Needs Assessment", "What is the actual unmet need, and whose need is it?",
          NEEDS_SLOTS, schemas.NeedsAnalysis,
          "Separate what institutions observe from what people express, feel and prioritise. The disagreements between them are the finding."),
    Stage("contextual_analysis", "Contextual Analysis", "What sustains the problem, and what has already been tried?",
          CONTEXT_SLOTS, schemas.ContextAnalysis,
          "History, society, governance, economy, environment and the health system, then a root cause analysis. Cultural statements are hypotheses until the community confirms them."),
    Stage("evidence_review", "Evidence Review", "What does the evidence say, and does it apply here?",
          EVIDENCE_SLOTS, schemas.EvidenceReview,
          "Searches the reference corpus, adds the most relevant records to this investigation's evidence library, and appraises everything in it for applicability to this community."),
    Stage("intervention_curation", "Intervention Curation", "Which interventions fit this community, and why?",
          INTERVENTION_SLOTS, schemas.InterventionCuration,
          "Alternatives are generated only after the earlier stages are complete or explicitly marked unavailable. No single winner is selected and nothing is final until a qualified person has reviewed it."),
    Stage("evaluation", "Evaluation", "How will we know whether it worked, and for whom?",
          EVALUATION_SLOTS, schemas.EvaluationFramework,
          "Indicators, evaluation designs and feedback loops. Baselines are cited where they exist and marked 'to be collected' where they do not."),
])

ORDER = list(STAGES)
# Bump when a change to the pipeline should make file-based investigations re-run.
PIPELINE_VERSION = "2"
SECTION_OF = {"community_profile": "profile", "problem_validation": "validation", "needs_assessment": "needs",
              "contextual_analysis": "context", "evidence_review": "evidence_review",
              "intervention_curation": "interventions", "evaluation": "evaluation"}
STAGE_OF_SECTION = {v: k for k, v in SECTION_OF.items()}

# A stage with one of these statuses lets later stages proceed.
PASSABLE = ("complete", "partial", "unavailable")

CRITERIA = [
    "Expected health impact", "Strength of scientific evidence", "Community acceptance", "Cultural compatibility",
    "Financial feasibility", "Technical feasibility", "Institutional readiness",
    "Political and administrative feasibility", "Equity and accessibility", "Scalability", "Sustainability",
    "Implementation risk (high = risky)",
]

VERDICTS = {
    "insufficient_evidence": "Insufficient evidence",
    "plausible_unconfirmed": "Plausible, not confirmed locally",
    "supported": "Supported by local measured evidence",
    "contradicted": "Contradicted by the evidence",
}
VERDICT_RANK = {"insufficient_evidence": 0, "plausible_unconfirmed": 1, "supported": 2}
