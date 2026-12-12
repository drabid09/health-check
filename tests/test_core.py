from types import SimpleNamespace

from chi.llm.provider import redact
from chi.models import Evidence, Fact
from chi.pipeline import engine
from chi.pipeline.verify import verify
from chi.reference import harvest, index


def F(**kw):
    base = {"statement": "s", "basis": "evidence", "refs": [], "confidence": "high", "caveat": ""}
    base.update(kw)
    return base


def test_verify_removes_invented_citations_and_downgrades():
    ev = {"E1": SimpleNamespace(verified=False)}
    out, flags = verify({"x": [F(refs=["E999"])]}, ev, {"F1"})
    f = out["x"][0]
    assert f["refs"] == [] and f["basis"] == "ai_hypothesis" and f["confidence"] == "low"
    assert any("do not exist" in m for m in flags)


def test_verify_evidence_claim_citing_only_facts_becomes_recorded_input():
    out, _ = verify({"x": F(refs=["F1"])}, {}, {"F1"})
    assert out["x"]["basis"] == "recorded_input"


def test_verify_caps_confidence_on_unchecked_sources_but_not_checked_ones():
    ev = {"E1": SimpleNamespace(verified=False), "E2": SimpleNamespace(verified=True)}
    out, _ = verify({"a": F(refs=["E1"]), "b": F(refs=["[e2]"])}, ev, set())
    assert out["a"]["confidence"] == "moderate"
    assert out["b"]["confidence"] == "high" and out["b"]["refs"] == ["E2"]


def test_verify_drops_appraisals_of_unknown_evidence():
    ev = {"E1": SimpleNamespace(verified=False)}
    out, flags = verify({"appraisals": [{"ref": "E1", "key_finding": F(refs=["E1"])}, {"ref": "E7", "key_finding": F()}]}, ev, set())
    assert [a["ref"] for a in out["appraisals"]] == ["E1"] and any("appraisal" in m for m in flags)


def test_redact_identifiers_but_not_ordinary_numbers():
    text, n = redact("Call 9841234567 or mail a.b@example.org. Citizen no 123456789012. In 2016 coverage was 43.5% of 12000 women.")
    assert n == 3
    assert "9841234567" not in text and "example.org" not in text and "123456789012" not in text
    assert "2016" in text and "43.5" in text and "12000" in text


def test_verdict_ceiling_depends_on_evidence_class(db, inv):
    assert engine.verdict_ceiling([], [])[0] == "insufficient_evidence"
    national = Evidence(investigation_id=inv.id, kind="secondary_data", title="National survey", geo_scope="national")
    news_local = Evidence(investigation_id=inv.id, kind="news", title="Local news", geo_scope="district")
    local = Evidence(investigation_id=inv.id, kind="primary_data", title="Ward register", geo_scope="community")
    db.add_all([national, news_local, local])
    db.flush()
    assert engine.verdict_ceiling([national], [])[0] == "plausible_unconfirmed"
    assert engine.verdict_ceiling([news_local], [])[0] == "insufficient_evidence"   # a news report is not measurement
    ceiling, reason = engine.verdict_ceiling([national, local], [])
    assert ceiling == "supported" and "None of it has yet been checked" in reason


def test_reference_index_search_and_series():
    hits = index.search("antenatal care attendance")
    keys = [h["key"] for h in hits]
    assert "MED:1" in keys and "worldbank:TEST.ANC" in keys
    assert index.search("the of and") == []
    doc = index.get("worldbank:TEST.ANC")
    pts, _ = index.plain_series(dict(doc["meta"], source=doc["source"], geo_level=doc["geo_level"]))
    assert pts == [(1996, 20.0), (2006, 40.0), (2016, 80.0)]
    assert index.describe_trend(pts)["direction"] == "increasing"
    flat = index.get("worldbank:TEST.FLAT")
    pts, _ = index.plain_series(dict(flat["meta"], source="worldbank", geo_level="national"))
    assert index.describe_trend(pts)["direction"] == "stable"
    assert index.stats()["total"] == 4


def test_withheld_abstract_is_not_indexed_as_text():
    doc = index.get("MED:2")
    assert doc["meta"]["abstract_withheld"] is True and doc["body"].startswith("MeSH:")


def test_harvest_helpers():
    assert harvest.clean("<h4>Background</h4> Rates &amp; <i>ratios</i>") == "Background Rates & ratios"
    rows = harvest.group_dhs(
        [{"IndicatorId": "X", "Indicator": "Ind", "SurveyYear": 2016, "SurveyId": "S2", "Value": 2, "CILow": "", "CharacteristicLabel": "..Hill"},
         {"IndicatorId": "X", "Indicator": "Ind", "SurveyYear": 2011, "SurveyId": "S1", "Value": 1, "CILow": 0.5, "CIHigh": 1.5, "CharacteristicLabel": "..Hill"}],
        {"X": {"definition": "d"}}, "TST", "TS", "subnational", "2000-01-01")
    assert rows[0]["definition"] == "d" and [o["year"] for o in rows[0]["observations"]] == [2011, 2016]
    assert rows[0]["observations"][0]["low"] == 0.5 and rows[0]["observations"][1]["label"] == "Hill"


def test_query_expansion_bridges_spelling_and_standard_equivalents():
    assert "diarrhea" in index.expand(["diarrhoea"]) and "diarrhoea" in index.expand(["diarrhea"])
    assert "utilization" in index.expand(["utilisation"]) and "prenatal" in index.expand(["antenatal"])
    assert [h["key"] for h in index.search("diarrhea", kind="indicator")] == ["worldbank:TEST.FLAT"]   # fixture says "Diarrhoea"
    assert "MED:1" in [h["key"] for h in index.search("prenatal", kind="literature")]                   # fixture says "antenatal"


def test_place_name_boosts_but_never_matches_alone():
    assert index.search_literature("", place="Testland") == []
    hits = index.search_literature("antenatal care", place="Testland")
    assert hits[0]["key"] == "MED:1" and hits[0]["place_match"] == ["testland"]
