"""Turn a stage run's output into display blocks, and assemble the investigation report.

A block is a dict with: id, type, title, origin ("records" = computed from what
people recorded and retrieved; "model" = generated analysis) and type-specific
fields. The same blocks feed the stage pages and the 21-section report.
"""
from ..models import PROVENANCE
from .stages import CRITERIA, ORDER, STAGES, VERDICTS
from .verify import count_findings


def B(id, type, title, origin="model", **kw):
    return dict(id=id, type=type, title=title, origin=origin, **kw)


def findings(id, title, items, empty="Nothing identified from the record."):
    return B(id, "findings", title, items=items or [], empty=empty)


def gaps(id, title, items):
    return B(id, "gaps", title, items=items or [])


def _slots_block(id, title, checks):
    rows = [[r["label"], r["status"], ", ".join(r["refs"]) or "—",
             ", ".join("%s %d" % (PROVENANCE.get(k, k).split(" ")[0].lower(), v) for k, v in r["by_provenance"].items()) or "—"]
            for r in checks.get("slots", [])]
    return B(id, "table", title, origin="records", columns=["Area", "Status", "Recorded facts", "How known"], rows=rows)


def stage_blocks(stage_key, output):
    output = output or {}
    c, a = output.get("checks") or {}, output.get("analysis")
    out = []
    for i, flag in enumerate(c.get("flags") or []):
        out.append(B("flag%d" % i, "notice", "", origin="records", level="warn", text=flag))

    if stage_key == "community_profile":
        if a:
            out += [B("summary", "text", "Summary", text=a["summary"]),
                    findings("characteristics", "Key characteristics", a["key_characteristics"]),
                    findings("vulnerable", "Vulnerable and underserved groups", a["vulnerable_groups"]),
                    B("assumptions", "list", "Assumptions the record does not support", items=a["assumptions_to_avoid"]),
                    gaps("gaps", "Critical gaps", a["critical_gaps"])]
        out.append(_slots_block("coverage", "Profile coverage", c))

    elif stage_key == "problem_validation":
        verdict = output.get("verdict")
        out.append(B("verdict", "verdict", "Validation verdict", origin="records",
                     verdict=verdict, label=VERDICTS.get(verdict, "Not assessed"),
                     ceiling=VERDICTS.get(c.get("verdict_ceiling")), reason=c.get("ceiling_reason"),
                     rationale=a["verdict_rationale"] if a else ""))
        if a:
            out += [B("restated", "text", "The problem, restated", text=a["restated_problem"]),
                    B("answers", "qa", "The ten validation questions", items=a["answers"]),
                    findings("supporting", "Supporting evidence", a["supporting_evidence"]),
                    findings("contradicting", "Contradicting evidence", a["contradicting_evidence"]),
                    findings("alternatives", "Alternative explanations", a["alternative_explanations"]),
                    B("trend", "trend_assessment", "Trend", direction=a["trend"]["direction"],
                      level=a["trend"]["geographic_level"], finding=a["trend"]["assessment"]),
                    gaps("data_needed", "Data needed to settle it", a["data_needed"])]
        inv = c.get("inventory") or {}
        out.append(B("inventory", "table", "Evidence available for validation", origin="records",
                     columns=["Class", "Items"],
                     rows=[["Measured, at community / municipality / district level", ", ".join(inv.get("measured_local", [])) or "none"],
                           ["…of which checked against source by a person", ", ".join(inv.get("measured_local_checked", [])) or "none"],
                           ["Measured, wider area (province, national, elsewhere)", ", ".join(inv.get("measured_wider", [])) or "none"],
                           ["Community testimony", ", ".join(inv.get("testimony", [])) or "none"]]))
        if c.get("national_context"):
            out.append(B("national", "national_context", "National context from the reference corpus", origin="records",
                         items=c["national_context"],
                         note="National series matched to the concern by keyword. They describe the country, not this community, "
                              "and the first-to-last change is a description, not a tested trend."))
        out.append(_slots_block("questions", "Validation questions: what is recorded", c))

    elif stage_key == "needs_assessment":
        if a:
            groups = {}
            for n in a["needs"]:
                groups.setdefault(n["need_type"], []).append(n["need"])
            out += [B("summary", "text", "Summary", text=a["summary"]),
                    B("needs", "needs_matrix", "Needs by type", groups=groups),
                    findings("discrepancies", "Where the kinds of need disagree", a["discrepancies"]),
                    findings("symptom", "Symptom or cause?", a["symptom_or_cause"]),
                    B("barriers", "barriers", "Barrier hypotheses", items=a["barrier_hypotheses"]),
                    findings("inst_vs_comm", "Institutional and community priorities", a["institutional_vs_community"]),
                    gaps("field", "Field research recommended", a["field_research"])]
        out.append(_slots_block("matrix", "Needs recorded, by type", c))

    elif stage_key == "contextual_analysis":
        if a:
            rc = a["root_causes"]
            out += [B("summary", "text", "Summary", text=a["summary"]),
                    B("history_review", "history_review", "Review of previous interventions", items=a["historical_review"]),
                    findings("duplication", "Duplication risks", a["duplication_risks"]),
                    findings("sociocultural", "Sociocultural", a["sociocultural"]),
                    findings("behavioural", "Behavioural", a["behavioural"]),
                    findings("governance", "Governance and policy", a["governance_and_policy"]),
                    findings("economic", "Economic", a["economic"]),
                    findings("environmental", "Environmental and geographic", a["environmental_and_geographic"]),
                    findings("health_system", "Health system", a["health_system"]),
                    B("root_causes", "root_causes", "Root cause analysis", levels=[
                        ("Direct causes", rc["direct_causes"]), ("Contributing factors", rc["contributing_factors"]),
                        ("Structural causes", rc["structural_causes"]), ("Systemic barriers", rc["systemic_barriers"]),
                        ("Possible intervention points", rc["possible_intervention_points"])]),
                    findings("interactions", "How the dimensions interact", a["interactions"]),
                    B("causation", "list", "Where association must not be read as cause", items=a["causation_caveats"]),
                    gaps("validation", "To validate with the community", a["validation_needed"])]
        if c.get("history"):
            rows = []
            for h in c["history"]:
                d = h.get("details") or {}
                rows.append([h["ref"], h["statement"], d.get("organisation", "—"), d.get("period", "—"),
                             d.get("outcomes", "—"), d.get("evaluation", "not recorded")])
            out.append(B("history", "table", "Previous interventions recorded", origin="records",
                         columns=["Ref", "Intervention", "Organisation", "Period", "Reported outcomes", "Evaluation finding"], rows=rows))
        out.append(_slots_block("coverage", "Context recorded, by dimension", c))

    elif stage_key == "evidence_review":
        if a:
            out += [B("summary", "text", "Summary", text=a["summary"]),
                    B("appraisals", "appraisals", "Evidence matrix", items=a["appraisals"]),
                    findings("synthesis", "Synthesis", a["synthesis"]),
                    findings("conflicts", "Conflicting evidence", a["conflicting_evidence"]),
                    findings("national", "National context", a["national_context"]),
                    gaps("gaps", "Evidence gaps", a["evidence_gaps"])]
        if c.get("retrieved") is not None:
            corpus = c.get("corpus") or {}
            out.append(B("retrieved", "retrieved", "Retrieved from the reference corpus", origin="records", items=c["retrieved"],
                         note="Keyword retrieval (BM25) over %s reference documents covering %s–%s. Search terms, including "
                              "spelling variants: %s. Records naming the district or province are ranked higher. "
                              "Retrieved records are unappraised until a person checks them." % (
                                  "{:,}".format(corpus.get("total", 0)), corpus.get("year_min", "?"), corpus.get("year_max", "?"),
                                  ", ".join(c.get("query_terms") or []) or "none")))
        inv = c.get("inventory") or {}
        if inv:
            out.append(B("library", "table", "Evidence library", origin="records", columns=["Measure", "Count"],
                         rows=[["Items in library", inv.get("total", 0)], ["Checked against source by a person", inv.get("checked_by_person", 0)]]
                         + [["Scope: " + k, v] for k, v in sorted((inv.get("by_scope") or {}).items())]))

    elif stage_key == "intervention_curation":
        out.append(B("review_needed", "notice", "", origin="records", level="info",
                     text="Decision support, not a decision. Alternatives are not ranked into a single winner, and none should be "
                          "acted on until a qualified person has reviewed this stage and the community has been consulted."))
        if a:
            out += [B("readiness", "text", "Is the analysis ready to support action?", text=a["readiness_statement"]),
                    B("summary", "text", "Summary", text=a["summary"]),
                    B("alternatives", "interventions", "Intervention alternatives", items=a["alternatives"]),
                    B("comparison_matrix", "ratings", "Comparison across criteria", items=a["alternatives"], criteria=CRITERIA,
                      note="Qualitative ratings with the model's rationale. There is deliberately no total score."),
                    B("comparison", "text", "Comparison", text=a["comparison"]),
                    findings("set_aside", "Options considered and set aside", a["options_considered_and_set_aside"]),
                    B("assumptions", "list", "Assumptions", items=a["assumptions"]),
                    gaps("before", "Required before implementation", a["required_before_implementation"])]
        out.append(_slots_block("inputs", "Recorded for this stage", c))

    elif stage_key == "evaluation":
        if a:
            rows = [[i["indicator_type"], i["indicator"], i["definition"], i["data_source"], i["frequency"],
                     i["baseline_status"], i["linked_to"]] for i in a["indicators"]]
            out += [B("summary", "text", "Summary", text=a["summary"]),
                    B("indicators", "table", "Indicator framework",
                      columns=["Type", "Indicator", "Definition", "Data source", "Frequency", "Baseline", "Measures"], rows=rows),
                    B("designs", "table", "Evaluation designs", columns=["Design", "Why appropriate", "Feasibility", "Ethical considerations"],
                      rows=[[d["design"], d["why_appropriate"], d["feasibility"], d["ethical_considerations"]] for d in a["evaluation_designs"]]),
                    B("feedback", "list", "Community feedback mechanisms", items=a["community_feedback"]),
                    B("learning", "list", "Learning and adaptation", items=a["learning_and_adaptation"]),
                    B("validity", "list", "Threats to validity", items=a["threats_to_validity"])]
        out.append(_slots_block("inputs", "Recorded for this stage", c))

    if output.get("verification"):
        out.append(B("verification", "list", "Evidence verification: changes made to the model's output", origin="records",
                     items=output["verification"]))
    return out


def finding_tally(output):
    return count_findings((output or {}).get("analysis") or {})


# --------------------------------------------------------------------------- report
REPORT_SECTIONS = [
    ("Executive summary", None),
    ("Community profile", [("community_profile", ["summary", "characteristics", "vulnerable", "assumptions", "gaps", "coverage"])]),
    ("Public health problem description", [("problem_validation", ["restated"])]),
    ("Problem validation", [("problem_validation", ["verdict", "answers", "supporting", "contradicting", "alternatives", "inventory", "data_needed"])]),
    ("Needs assessment", [("needs_assessment", ["summary", "needs", "barriers", "field", "matrix"])]),
    ("Real needs versus observed needs", [("needs_assessment", ["discrepancies", "symptom", "inst_vs_comm"])]),
    ("Epidemiological analysis", [("problem_validation", ["trend", "national"])]),
    ("Historical intervention review", [("contextual_analysis", ["history", "history_review", "duplication"])]),
    ("Sociological and cultural analysis", [("contextual_analysis", ["sociocultural", "behavioural", "validation"])]),
    ("Political and governance analysis", [("contextual_analysis", ["governance"])]),
    ("Economic analysis", [("contextual_analysis", ["economic"])]),
    ("Environmental analysis", [("contextual_analysis", ["environmental"])]),
    ("Root cause analysis", [("contextual_analysis", ["health_system", "root_causes", "interactions", "causation"])]),
    ("Evidence review", [("evidence_review", ["summary", "appraisals", "synthesis", "conflicts", "national", "gaps", "retrieved"])]),
    ("Intervention alternatives", [("intervention_curation", ["review_needed", "readiness", "summary", "alternatives", "comparison_matrix", "comparison", "set_aside"])]),
    ("Community-specific recommendations", "adaptation"),
    ("Preventive strategies", "prevention"),
    ("Implementation considerations", [("intervention_curation", ["assumptions", "before"])]),
    ("Monitoring and evaluation framework", [("evaluation", ["summary", "indicators", "designs", "feedback", "learning", "validity"])]),
    ("Limitations and uncertainties", "limitations"),
    ("References and sources", "references"),
]

PREVENTION = ("primary_prevention", "secondary_prevention", "tertiary_prevention", "health_promotion")


def build_report(inv, runs, evidence, reviews):
    """runs: {stage_key: StageRun or None}. Returns a list of {number, title, blocks, empty_reason}."""
    by_stage = {k: {b["id"]: b for b in stage_blocks(k, r.output)} if (r is not None and r.status in ("complete", "partial")) else {}
                for k, r in runs.items()}
    analysis = {k: ((r.output or {}).get("analysis") if r is not None else None) for k, r in runs.items()}
    alts = (analysis.get("intervention_curation") or {}).get("alternatives") or []
    sections = []
    for number, (title, spec) in enumerate(REPORT_SECTIONS, 1):
        blocks, reason = [], ""
        if spec is None:
            val = runs.get("problem_validation")
            verdict = (val.output or {}).get("verdict") if val is not None else None
            rows = [["Place", inv.place], ["Reported concern", inv.reported_concern], ["Reported by", inv.reported_by or "not recorded"],
                    ["Target population", inv.target_population or "not recorded"],
                    ["Validation verdict", VERDICTS.get(verdict, "Not assessed")]]
            blocks.append(B("overview", "table", "", origin="records", columns=["", ""], rows=rows))
            for k in ORDER:
                a = analysis.get(k)
                if a and a.get("summary"):
                    blocks.append(B("s_" + k, "text", STAGES[k].title, text=a["summary"]))
            rv = [r for r in reviews if r.stage == "intervention_curation"]
            blocks.append(B("review", "notice", "", origin="records", level="info" if rv else "warn",
                            text=("Intervention alternatives reviewed by %s (%s): %s." % (rv[-1].reviewer, rv[-1].role or "role not given", rv[-1].decision.replace("_", " ")))
                            if rv else "The intervention alternatives in this report have not been reviewed by a qualified person."))
        elif spec == "adaptation":
            if alts:
                blocks.append(B("adapt", "table", "What must differ in this community", columns=["Alternative", "Adaptation for this community", "Why it may work here", "Why it may not"],
                                rows=[[x["name"], x["adaptation_for_this_community"], x["why_it_may_work_here"], x["why_it_may_not_work_here"]] for x in alts]))
        elif spec == "prevention":
            prev = [x for x in alts if x["approach"] in PREVENTION]
            if prev:
                blocks.append(B("prev", "table", "Preventive and health-promotion alternatives", columns=["Alternative", "Approach", "Cause targeted", "Expected benefit"],
                                rows=[[x["name"], x["approach"].replace("_", " "), x["cause_targeted"]["statement"], x["expected_benefit"]] for x in prev]))
            elif alts:
                reason = "None of the alternatives generated is primarily preventive."
        elif spec == "limitations":
            items = []
            for k in ORDER:
                r = runs.get(k)
                if r is None:
                    items.append("%s: not run." % STAGES[k].title)
                    continue
                if r.status == "unavailable":
                    items.append("%s: marked unavailable. %s" % (STAGES[k].title, r.note))
                elif r.status == "partial":
                    items.append("%s: structured checks only; no model analysis. %s" % (STAGES[k].title, r.note))
                for f in ((r.output or {}).get("checks") or {}).get("flags", []):
                    items.append("%s: %s" % (STAGES[k].title, f))
                for f in (r.output or {}).get("verification", []):
                    items.append("%s (verification): %s" % (STAGES[k].title, f))
            items.append("Analysis marked as generated was produced by a language model from the recorded facts and evidence library. "
                         "Statements labelled as hypotheses are not findings.")
            blocks.append(B("limits", "list", "", origin="records", items=items))
        elif spec == "references":
            blocks.append(B("refs", "references", "", origin="records", items=evidence))
        else:
            for stage_key, ids in spec:
                for bid in ids:
                    if bid in by_stage.get(stage_key, {}):
                        blocks.append(by_stage[stage_key][bid])
            if not blocks:
                src = runs.get(spec[0][0])
                reason = ("%s was marked unavailable: %s" % (STAGES[spec[0][0]].title, src.note)) if (src is not None and src.status == "unavailable") \
                    else "Not yet produced. Run the %s stage." % STAGES[spec[0][0]].title
        if not blocks and not reason:
            reason = "Not yet produced."
        sections.append({"number": number, "title": title, "blocks": blocks, "empty_reason": reason})
    return sections
