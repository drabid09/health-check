import base64
import json

from chi import ask, batch, site
from chi.llm import provider as provider_mod

from conftest import FakeProvider


def test_retrieval_only_answer_reports_data_and_sources_without_generated_text():
    rec = ask.build_answer("How has antenatal care attendance changed?", 7, "someone")
    assert rec["model_ready"] is False and rec["answer"] == [] and "retrieval only" in rec["note"]
    keys = [s["key"] for s in rec["sources"]]
    assert "worldbank:TEST.ANC" in keys and "MED:1" in keys
    point = next(d for d in rec["data"] if d["key"] == "worldbank:TEST.ANC")
    assert point["trend"]["direction"] == "increasing" and point["points"][0] == [1996, 20.0] or point["points"][0] == (1996, 20.0)
    assert ask.build_answer("zzzz qqqq", 8)["note"].startswith("Nothing in the repository")


def test_generated_answer_is_verified_and_round_trips_through_the_issue_comment():
    provider_mod.set_provider(FakeProvider(refs=("R1", "R99")))
    rec = ask.build_answer("antenatal care attendance", 9)
    assert rec["model_ready"] and rec["answer"][0]["refs"] == ["R1"]          # R99 was invented and removed
    assert any("do not exist" in f for f in rec["flags"])
    assert rec["answer"][0]["confidence"] == "moderate"                      # corpus sources are unchecked by a person
    md = ask.to_markdown(rec, "https://example.org/site/")
    assert "Evidence-backed" in md and "`R1`" in md and "Sources retrieved" in md
    payload = md.split(ask.MARK)[1].split(" -->")[0]
    assert json.loads(base64.b64decode(payload).decode("utf-8")) == json.loads(json.dumps(rec))


def test_investigations_in_the_repository_are_retrievable(tmp_path):
    f = tmp_path / "investigations" / "ward-9"
    f.mkdir(parents=True)
    (f / "investigation.yaml").write_text("title: Ward 9 water\nreported_concern: Cholera outbreak after the flood\nplace: {district: Testdistrict}\n")
    batch.run_folder(f, log=lambda m: None)
    docs = ask.investigation_docs("cholera outbreak", tmp_path / "investigations")
    assert docs and docs[0]["key"] == "investigation:ward-9" and "Cholera outbreak" in docs[0]["body"]
    assert ask.investigation_docs("tuberculosis", tmp_path / "investigations") == []


def test_question_is_read_from_the_site_or_the_form():
    assert ask.question_from_issue("Maternal mortality?", "What about maternal mortality?") == "What about maternal mortality?"
    assert ask.question_from_issue("Question: x", "### Question\n\nHow many?\n\n### Other\n\nignored") == "How many?"
    assert ask.question_from_issue("Question: Fallback title", "") == "Fallback title"


def test_site_exports_search_index_series_and_app_shell(tmp_path):
    n = site.build(tmp_path / "_site", tmp_path / "none")
    out = tmp_path / "_site"
    docs = json.loads((out / "data" / "search" / "TST.json").read_text())
    info = json.loads((out / "data" / "site.json").read_text())
    assert n == 0 and len(docs) == 4 and info["corpus"]["total"] == 4 and info["series"] == 2
    assert info["primary"] == "TST" and info["countries"][0]["name"] == "Testland" and json.loads((out / "data" / "compare.json").read_text()) == {}
    anc = next(d for d in docs if d["k"] == "worldbank:TEST.ANC")
    assert anc["v"] == [1996, 20.0, 2016, 80.0, "increasing"] and anc["n"] == 3
    assert isinstance(anc["id"], str) and len(anc["id"]) == 14                     # a permanent id derived from the indicator key
    series = json.loads((out / "data" / "series" / ("%s.json" % anc["id"])).read_text())
    assert series["points"] == [[1996, 20.0], [2006, 40.0], [2016, 80.0]] and series["url"].startswith("https://")
    withheld = next(d for d in docs if d["k"] == "MED:2")
    assert withheld["a"] == 0 and withheld["x"].startswith("Tuberculosis")
    stored = next(d for d in docs if d["k"] == "MED:1")
    assert stored["a"] == 1 and "Synthetic abstract" not in json.dumps(stored)      # index terms only, never abstract text
    shell = (out / "index.html").read_text()
    assert 'src="static/site.js?v=' in shell and 'href="static/app.css?v=' in shell           # a new build never runs an old cached script
    assert "Content-Security-Policy" in shell and "api.github.com" in shell
    assert (out / "static" / "site.js").exists()


def test_analysis_mode_returns_perspectives_actions_and_verified_citations():
    provider_mod.set_provider(FakeProvider(refs=("R1", "R77")))
    rec = ask.build_answer("antenatal care attendance", 11, mode="analysis")
    a = rec["analysis"]
    assert rec["mode"] == "analysis" and rec["model_ready"] and rec["answer"] == []
    assert a["perspectives"][0]["findings"][0]["refs"] == ["R1"] and a["what_to_do"][0]["how"] == ["text"]
    assert a["seen_elsewhere"][0]["what_was_done"]["basis"] == "evidence" and any("do not exist" in f for f in rec["flags"])
    md = ask.to_markdown(rec, "https://example.org/site/")
    assert "What could be done" in md and "Find out first" in md and ask.MARK in md
    prompt = provider_mod.get_provider().calls[0]["user"]
    assert "analyse a public health problem from several perspectives" in prompt and 'country="Testland"' in prompt


def test_small_talk_through_github_gets_a_reply_without_search_model_or_gap_task():
    fake = FakeProvider()
    provider_mod.set_provider(fake)
    for text in ["hi", "Namaste!", "how are you?", "what's up", "thanks a lot", "what can you do", "ok", "bye"]:
        rec = ask.build_answer(text, 40)
        assert rec["kind"] == "conversation" and rec["note"] and rec["sources"] == [] and rec["answer"] == [], text
        assert ask.open_gap(rec, "owner/repo") is None                    # nothing is "missing": no task is opened
        assert rec["note"] in ask.to_markdown(rec) and ask.MARK in ask.to_markdown(rec)
    assert fake.calls == []                                               # no model usage for a greeting
    for real in ["how has maternal mortality changed?", "why is stunting high in Karnali province?", "good antenatal care coverage?",
                 "hello, what does the data say about tuberculosis incidence and treatment success"]:
        assert ask.small_talk(real) is None, real
    assert ask.build_answer("hi", 41, mode="analysis").get("kind") != "conversation"
