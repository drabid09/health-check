import json
import re
from pathlib import Path

import yaml

from chi import ask, batch, selfcheck
from chi.reference import harvest

ROOT = Path(__file__).parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def test_every_workflow_is_valid_and_never_interpolates_untrusted_text_into_a_shell():
    assert {w.name for w in WORKFLOWS} == {"ask.yml", "ci.yml", "harvest-literature.yml", "investigations.yml", "refresh-reference-data.yml", "selfcheck.yml"}
    for w in WORKFLOWS:
        doc = yaml.safe_load(w.read_text())
        assert doc["jobs"], w.name
        for job in doc["jobs"].values():
            assert "timeout-minutes" in job or job.get("uses") or w.name == "ci.yml" or set(job) >= {"needs"}, "%s: a job has no timeout" % w.name
            for step in job.get("steps", []):
                run = step.get("run") or ""
                # issue titles and bodies are attacker-controlled text: they must reach scripts through env, never inline
                assert not re.search(r"\$\{\{\s*github\.event\.issue\.(title|body)", run), "%s: %s" % (w.name, step.get("name"))
                assert not re.search(r"\$\{\{\s*inputs\.", run), "%s: %s" % (w.name, step.get("name"))


def test_issue_triggered_workflows_only_act_for_people_with_repository_access():
    for name in ("ask.yml", "investigations.yml"):
        doc = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
        job = next(iter(doc["jobs"].values()))
        assert "author_association" in job["if"] and "COLLABORATOR" in job["if"], name


def test_a_queued_investigation_cannot_be_cancelled_by_a_later_push():
    doc = yaml.safe_load((ROOT / ".github" / "workflows" / "investigations.yml").read_text())
    assert "github.event.issue.number" in doc["concurrency"]["group"] and doc["concurrency"]["cancel-in-progress"] is False


def test_an_outage_does_not_shrink_the_indicator_data(tmp_path):
    path = tmp_path / "worldbank.jsonl"
    path.write_text(json.dumps({"code": "A", "retrieved": "2026-01-01"}) + "\n" + json.dumps({"code": "B", "retrieved": "2026-01-01"}) + "\n"
                    + json.dumps({"code": "C", "retrieved": "2026-01-01"}) + "\n")
    rows, missing = harvest.keep_previous(path, [{"code": "B", "retrieved": "2026-06-01"}],
                                          [{"code": "A", "reason": "HTTP Error 502: Bad Gateway"}, {"code": "C", "reason": "no data returned"}], ["A", "B", "C"])
    assert [r["code"] for r in rows] == ["A", "B"]                      # A kept from before; C really has no data, so it goes
    assert rows[1]["retrieved"] == "2026-06-01" and "kept the copy retrieved 2026-01-01" in missing[0]["reason"]


def test_a_failed_answer_still_reports_back_to_the_page():
    rec = ask.failure_record(5, "Why?", "answer", "https://example.org/run/1")
    assert rec["failed"] and "https://example.org/run/1" in rec["note"]
    assert ask.MARK in ask.to_markdown(rec) and "automation failed" in ask.to_markdown(rec)


def test_self_check_reports_failures_warnings_and_passes(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    assert selfcheck.check_token()[0] == selfcheck.WARN
    good = tmp_path / "investigations" / "fine"
    good.mkdir(parents=True)
    (good / "investigation.yaml").write_text("reported_concern: Fever cluster\n")
    batch.run_folder(good, log=lambda m: None)
    bad = tmp_path / "investigations" / "broken"
    bad.mkdir()
    (bad / "investigation.yaml").write_text("title: no concern\n")
    batch.run_folder(bad, log=lambda m: None)
    results = selfcheck.check_investigations(tmp_path / "investigations")
    assert any(s == selfcheck.FAIL and "broken" in m for s, m in results) and any("1 of 2" in m for s, m in results)
    assert [s for s, _ in selfcheck.check_corpus()] == [selfcheck.OK]
    wf = tmp_path / "wf.txt"
    wf.write_text("tests.yml success 2026-12-12T00:00:00Z https://x/1\nask.yml failure 2026-12-12T00:00:00Z https://x/2\nharvest-literature.yml never-run\n")
    assert [s for s, _ in selfcheck.check_workflows(wf)] == [selfcheck.OK, selfcheck.FAIL, selfcheck.WARN]
    text, failed = selfcheck.render(results + selfcheck.check_workflows(wf))
    assert failed == 2 and text.index("FAILED") < text.index("Warning") < text.index("| **OK**")
    assert selfcheck.check_site(None)[0][0] == selfcheck.WARN
