"""Evidence verification.

Runs over every model output before it is stored. It does not judge whether a
claim is true; it checks that the claim's stated basis is real:

  * a cited ref must exist in this investigation, otherwise it is removed
  * "evidence" needs at least one valid evidence ref, otherwise the finding is
    downgraded to recorded_input (if it cites facts) or ai_hypothesis
  * "recorded_input" needs at least one valid ref, otherwise ai_hypothesis
  * an ai_hypothesis cannot carry more than low confidence
  * a finding resting only on evidence no person has checked cannot be "high"
  * a hypothesis (which includes general knowledge) that states a figure gets a warning
    attached: the number has no source here

Every change is returned as a flag and shown beside the output.
"""
import re

REF = re.compile(r"^(?:[EFR]\d+|INV)$")       # evidence, fact, retrieved document, or the investigation's own header
EVIDENCE_PREFIXES = ("E", "R")


# A number with a unit: a percentage, a rate, a count of deaths or cases, a magnitude. Years alone are not figures.
FIGURE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|per cent\b|percent\b|per\s+\d[\d,]*|deaths\b|cases\b|million\b|billion\b|-?fold\b)", re.I)
UNSOURCED_FIGURE = "The figure in this statement has no source in the repository. Do not quote it without checking it."


def _is_finding(node):
    return isinstance(node, dict) and "statement" in node and "basis" in node and "refs" in node


def _check(finding, evidence, fact_refs, flags):
    label = '"%s"' % (finding["statement"][:70] + ("…" if len(finding["statement"]) > 70 else ""))
    cleaned, dropped = [], []
    for raw in finding.get("refs") or []:
        ref = str(raw).strip().strip("[]").upper()
        if REF.match(ref) and (ref in evidence or ref in fact_refs or ref == "INV"):
            if ref not in cleaned:
                cleaned.append(ref)
        else:
            dropped.append(str(raw))
    if dropped:
        flags.append("Removed citation(s) that do not exist in this investigation (%s) from %s." % (", ".join(dropped), label))
    finding["refs"] = cleaned
    ev_refs = [r for r in cleaned if r.startswith(EVIDENCE_PREFIXES)]
    original = finding["basis"]
    if finding["basis"] == "evidence" and not ev_refs:
        finding["basis"] = "recorded_input" if cleaned else "ai_hypothesis"
    elif finding["basis"] == "recorded_input" and not cleaned:
        finding["basis"] = "ai_hypothesis"
    if finding["basis"] != original:
        flags.append("Reclassified %s from %s to %s: it cites no valid supporting source." % (label, original, finding["basis"]))
    if finding["basis"] == "ai_hypothesis" and finding.get("confidence") in ("high", "moderate"):
        finding["confidence"] = "low"
        flags.append("Lowered confidence of hypothesis %s to low: it is not supported by a source." % label)
    if finding["basis"] == "ai_hypothesis" and FIGURE.search(finding["statement"]):
        # General knowledge and inference are welcome, but a number with nothing behind it must be visibly marked.
        if UNSOURCED_FIGURE not in (finding.get("caveat") or ""):
            finding["caveat"] = ((finding.get("caveat") or "").rstrip() + " " + UNSOURCED_FIGURE).strip()
        flags.append("Marked an unsourced figure in %s: it comes from general knowledge or inference, not from a source here." % label)
    if finding["basis"] == "evidence" and finding.get("confidence") == "high":
        if not any(getattr(evidence.get(r), "verified", False) for r in ev_refs):
            finding["confidence"] = "moderate"
            flags.append("Lowered confidence of %s to moderate: none of its sources has been checked by a person." % label)


def _walk(node, evidence, fact_refs, flags):
    if _is_finding(node):
        _check(node, evidence, fact_refs, flags)
    elif isinstance(node, dict):
        for value in node.values():
            _walk(value, evidence, fact_refs, flags)
    elif isinstance(node, list):
        for value in node:
            _walk(value, evidence, fact_refs, flags)


def verify(analysis, evidence, fact_refs):
    """evidence: {ref: object with .verified}; fact_refs: set of valid F-refs. Returns (analysis, flags)."""
    flags = []
    _walk(analysis, evidence, fact_refs, flags)
    # Evidence appraisals must be about an item that exists.
    if isinstance(analysis, dict) and isinstance(analysis.get("appraisals"), list):
        kept = []
        for a in analysis["appraisals"]:
            ref = str(a.get("ref", "")).strip().strip("[]").upper()
            if ref in evidence:
                a["ref"] = ref
                kept.append(a)
            else:
                flags.append("Removed an appraisal of %r: no such evidence item." % a.get("ref"))
        analysis["appraisals"] = kept
    return analysis, flags


def count_findings(node):
    """Tally findings by basis, for the summary line shown with each analysis."""
    totals = {"evidence": 0, "recorded_input": 0, "ai_hypothesis": 0}

    def walk(n):
        if _is_finding(n):
            totals[n["basis"]] = totals.get(n["basis"], 0) + 1
        elif isinstance(n, dict):
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(node)
    return totals
