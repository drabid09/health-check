import json
import os
import stat
import textwrap

import pytest
import yaml

from chi import batch, site
from chi.llm import provider as provider_mod
from chi.pipeline import schemas

from conftest import FakeProvider, build

SPEC = """
title: Low ANC attendance
place: {country: Testland, district: Testdistrict}
reported_concern: Few women attend antenatal care at the health post
reported_by: Health section
evidence:
  - id: register
    kind: primary_data
    title: Health post ANC register 2025
    geo_scope: community
    excerpt: 41 of 118 expected pregnancies had a first visit.
    checked_by: Reviewer, 2026-01-10
    url: "javascript:alert(1)"
facts:
  problem_validation:
    measured_evidence:
      - statement: The register shows 41 first visits among 118 expected pregnancies.
        how_known: verified
        source: register
  contextual_analysis:
    history:
      - statement: Mothers' group programme
        how_known: historical
        organisation: An NGO
"""


def folder(tmp_path, text=SPEC, slug="low-anc"):
    f = tmp_path / "investigations" / slug
    f.mkdir(parents=True)
    (f / "investigation.yaml").write_text(textwrap.dedent(text))
    return f


def test_file_based_run_is_complete_and_skipped_when_unchanged(tmp_path):
    f = folder(tmp_path)
    assert batch.run_folder(f, log=lambda m: None) == "ran"
    record = json.loads((f / "output" / "run.json").read_text())
    assert [record["stages"][k]["status"] for k in batch.ORDER] == ["partial"] * 7
    assert record["model_ready"] is False
    ev = {e["title"]: e for e in record["evidence"]}
    assert ev["Health post ANC register 2025"]["verified"] is True and ev["Health post ANC register 2025"]["url"] == ""
    fact = next(x for x in record["facts"] if x["key"] == "measured_evidence")
    assert fact["source"] == ev["Health post ANC register 2025"]["ref"]
    assert record["stages"]["problem_validation"]["output"]["checks"]["verdict_ceiling"] == "supported"
    assert any(a["action"] == "stage_run_finished" for a in record["audit"])
    assert batch.run_folder(f, log=lambda m: None) == "unchanged"
    (f / "investigation.yaml").write_text(textwrap.dedent(SPEC) + "objectives: Decide on outreach\n")
    assert batch.run_folder(f, log=lambda m: None) == "ran"


def test_gaining_a_model_provider_triggers_a_rerun(tmp_path):
    f = folder(tmp_path)
    batch.run_folder(f, log=lambda m: None)
    provider_mod.set_provider(FakeProvider())
    assert batch.run_folder(f, log=lambda m: None) == "ran"
    record = json.loads((f / "output" / "run.json").read_text())
    assert record["model_ready"] is True and record["stages"]["evaluation"]["status"] == "complete"


def test_locked_stage_is_reported_not_skipped_silently(tmp_path):
    f = folder(tmp_path, SPEC.split("  contextual_analysis:")[0])
    batch.run_folder(f, log=lambda m: None)
    stages = json.loads((f / "output" / "run.json").read_text())["stages"]
    assert stages["evidence_review"]["status"] == "partial"
    assert stages["intervention_curation"]["status"] is None and "previous interventions" in stages["intervention_curation"]["blocked_by"][0].lower()
    assert stages["evaluation"]["status"] is None


@pytest.mark.parametrize("bad,message", [
    ("title: x\n", "reported_concern"),
    ("reported_concern: x\nfacts: {made_up_stage: {}}\n", "unknown stage"),
    ("reported_concern: x\nfacts: {community_profile: {language: [{statement: s, how_known: certain}]}}\n", "how_known"),
    ("reported_concern: x\nfacts: {community_profile: {language: [{statement: s, source: nope}]}}\n", "not an evidence"),
    ("reported_concern: [unclosed\n", "could not be read"),
])
def test_invalid_files_produce_a_readable_error_page(tmp_path, bad, message):
    f = folder(tmp_path, bad, slug="broken")
    assert batch.run_folder(f, log=lambda m: None) == "invalid"
    record = json.loads((f / "output" / "run.json").read_text())
    assert message in record["error"]
    site.build(tmp_path / "_site", tmp_path / "investigations")
    assert message in (tmp_path / "_site" / "broken" / "index.html").read_text()


ISSUE = """### Reported public health concern

Children under five have repeated diarrhoea

### Who reported or identified it?

Female community health volunteers

### Target population

_No response_

### Country

Testland

### District

Testdistrict

### Previous interventions tried here

- Handwashing campaign 2019
- Water filter distribution

### If none are known, where did you look?

_No response_

### Before you submit

- [X] Nothing here identifies an individual person, and I understand it will be published.
"""


def test_issue_form_becomes_an_investigation_file(tmp_path):
    root = tmp_path / "investigations"
    f = batch.write_from_issue("Investigation: Diarrhoea in Ward 4", ISSUE, 12, root)
    assert f.name == "issue-12-diarrhoea-in-ward-4"
    spec = yaml.safe_load((f / "investigation.yaml").read_text())
    assert spec["title"] == "Diarrhoea in Ward 4" and spec["place"] == {"country": "Testland", "district": "Testdistrict"}
    assert spec["target_population"] == "" and spec["source_issue"] == 12
    assert [h["statement"] for h in spec["facts"]["contextual_analysis"]["history"]] == ["Handwashing campaign 2019", "Water filter distribution"]
    # editing the issue updates the headline fields but keeps what people added to the file
    spec["evidence"] = [{"id": "x", "kind": "news", "title": "Added later"}]
    (f / "investigation.yaml").write_text(yaml.safe_dump(spec))
    again = batch.write_from_issue("Investigation: Diarrhoea in Ward 4", ISSUE.replace("repeated diarrhoea", "frequent diarrhoea"), 12, root)
    spec2 = yaml.safe_load((again / "investigation.yaml").read_text())
    assert again == f and "frequent" in spec2["reported_concern"] and spec2["evidence"][0]["title"] == "Added later"
    with pytest.raises(batch.SpecError):
        batch.spec_from_issue("x", "no form here", 3)


def test_static_site_renders_reports_with_generated_blocks(tmp_path):
    provider_mod.set_provider(FakeProvider(refs=("E1", "F1")))
    f = folder(tmp_path, SPEC + "example: true\n")
    batch.run_folder(f, log=lambda m: None)
    n = site.build(tmp_path / "_site", tmp_path / "investigations")
    assert n == 1 and (tmp_path / "_site" / ".nojekyll").exists() and (tmp_path / "_site" / "static" / "app.css").exists()
    index = (tmp_path / "_site" / "index.html").read_text()
    report = (tmp_path / "_site" / "low-anc" / "index.html").read_text()
    card = json.loads((tmp_path / "_site" / "data" / "site.json").read_text())["investigations"][0]
    assert card["title"] == "Low ANC attendance" and card["slug"] == "low-anc" and card["example"] is True and card["model_ready"] is True
    for expected in ["Intervention alternatives", "Generated analysis", "Limitations and uncertainties", 'href="#ref-E1"', 'id="ref-E1"',
                     "../static/app.css", "investigations/low-anc/investigation.yaml"]:
        assert expected in report, expected
    assert 'href="/' not in report and 'href="/' not in index          # no links that only work on the app server


def fake_claude(tmp_path, payload):
    script = tmp_path / "claude"
    script.write_text("#!/bin/sh\ncat > /dev/null\ncat <<'JSON'\n%s\nJSON\n" % json.dumps(payload))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_claude_code_provider_reads_structured_output_and_reports_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
    answer = build(schemas.ReferenceAnswer)
    ok = provider_mod.ClaudeCodeProvider(fake_claude(tmp_path, {"type": "result", "is_error": False, "structured_output": answer,
                                                                "modelUsage": {"claude-opus-5-5": {}}, "usage": {"input_tokens": 10, "output_tokens": 5}}))
    assert ok.available()
    data, meta = ok.generate("system", "user", schemas.ReferenceAnswer)
    assert data == answer and meta["provider"] == "claude_code" and meta["model"] == "claude-opus-5-5"
    fenced = provider_mod.ClaudeCodeProvider(fake_claude(tmp_path, {"is_error": False, "result": "```json\n%s\n```" % json.dumps(answer)}))
    assert fenced.generate("s", "u", schemas.ReferenceAnswer)[0] == answer
    expired = provider_mod.ClaudeCodeProvider(fake_claude(tmp_path, {"is_error": True, "result": "Failed to authenticate: OAuth session expired"}))
    with pytest.raises(provider_mod.ProviderError, match="setup-token"):
        expired.generate("s", "u", schemas.ReferenceAnswer)
    wrong = provider_mod.ClaudeCodeProvider(fake_claude(tmp_path, {"is_error": False, "structured_output": {"answer": "not a list"}}))
    with pytest.raises(provider_mod.ProviderError, match="expected structure"):
        wrong.generate("s", "u", schemas.ReferenceAnswer)
    missing = provider_mod.ClaudeCodeProvider(str(tmp_path / "no-such-binary"))
    assert missing.available() is False


def test_claude_code_provider_runs_locked_down(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token")
    monkeypatch.setenv("SOME_OTHER_SECRET", "must-not-leak")
    log = tmp_path / "seen.txt"
    script = tmp_path / "claude"
    script.write_text('#!/bin/sh\n{ pwd; echo "ARGS: $*"; env; } > "%s"\ncat > /dev/null\necho \'{"is_error": false, "structured_output": %s}\'\n'
                      % (log, json.dumps(build(schemas.ReferenceAnswer))))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    provider_mod.ClaudeCodeProvider(str(script)).generate("system", "user", schemas.ReferenceAnswer)
    seen = log.read_text()
    assert "--tools  --strict-mcp-config" in seen and "--no-session-persistence" in seen and "--disable-slash-commands" in seen
    assert "SOME_OTHER_SECRET" not in seen and "chi-claude-" in seen.splitlines()[0]
