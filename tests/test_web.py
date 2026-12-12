from chi.llm import provider as provider_mod

from conftest import FakeProvider


def create(client):
    r = client.post("/investigations", data={"reported_concern": "Few women attend antenatal care", "district": "Testdistrict",
                                             "reported_by": "Health section"}, follow_redirects=False)
    assert r.status_code == 303
    return int(r.headers["location"].rsplit("/", 1)[1])


def test_pages_render(client):
    inv = create(client)
    for path in ["/", "/investigations/new", "/investigations/%d" % inv, "/investigations/%d/stage/community_profile" % inv,
                 "/investigations/%d/evidence" % inv, "/investigations/%d/report" % inv, "/investigations/%d/audit" % inv,
                 "/reference", "/reference?q=antenatal+care", "/reference/doc/worldbank:TEST.ANC", "/reference/doc/MED:2", "/docs"]:
        r = client.get(path)
        assert r.status_code == 200, path
    assert "<svg" in client.get("/reference/doc/worldbank:TEST.ANC").text
    assert client.get("/investigations/999").status_code == 404


def test_record_fact_run_stage_and_review_through_the_ui(client):
    inv = create(client)
    r = client.post("/investigations/%d/facts" % inv, data={"section": "profile", "key": "demographics", "statement": "About 3,200 residents",
                                                            "provenance": "estimated", "as_of": "2021"}, follow_redirects=False)
    assert r.status_code == 303
    assert client.post("/investigations/%d/facts" % inv, data={"section": "profile", "key": "nonsense", "statement": "x"}).status_code == 400
    provider_mod.set_provider(FakeProvider())
    client.post("/investigations/%d/stage/community_profile/run" % inv)
    page = client.get("/investigations/%d/stage/community_profile" % inv).text
    assert "About 3,200 residents" in page and "Hypothesis, not validated" in page and "Generated analysis" in page
    # a locked stage shows why and the run is refused
    client.post("/investigations/%d/stage/intervention_curation/run" % inv)
    assert "This stage is locked" in client.get("/investigations/%d/stage/intervention_curation" % inv).text
    report = client.get("/investigations/%d/report" % inv).text
    assert "Limitations and uncertainties" in report and "Not yet produced" in report
    assert "stage run finished" in client.get("/investigations/%d/audit" % inv).text


def test_evidence_upload_and_check(client):
    inv = create(client)
    r = client.post("/investigations/%d/evidence" % inv, data={"kind": "primary_data", "geo_scope": "community"},
                    files={"file": ("register.csv", b"month,first_anc\n2025-01,4\n", "text/csv")}, follow_redirects=False)
    assert r.status_code == 303
    assert client.post("/investigations/%d/evidence" % inv, data={"kind": "primary_data"},
                       files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code == 400
    page = client.get("/investigations/%d/evidence" % inv).text
    assert "register.csv" in page and "Not yet checked" in page
    client.post("/investigations/%d/evidence/1/update" % inv, data={"verified": "on", "geo_scope": "community", "checked_by": "Reviewer"})
    assert "Checked 20" in client.get("/investigations/%d/evidence" % inv).text


def test_api(client):
    assert client.get("/api/health").json()["reference_documents"] == 4
    inv = client.post("/api/investigations", json={"reported_concern": "Diarrhoea cases rising", "district": "Testdistrict"}).json()
    assert inv["stages"]["community_profile"] is None
    assert client.post("/api/investigations/%d/facts" % inv["id"], json={"stage": "problem_validation", "key": "what", "statement": "x"}).status_code == 201
    assert client.post("/api/investigations/%d/facts" % inv["id"], json={"stage": "problem_validation", "key": "bad", "statement": "x"}).status_code == 400
    blocked = client.post("/api/investigations/%d/stages/evaluation/run" % inv["id"])
    assert blocked.status_code == 409 and len(blocked.json()["detail"]["blocked"]) == 6
    ok = client.post("/api/investigations/%d/stages/community_profile/run" % inv["id"]).json()
    assert ok["status"] == "partial"
    assert len(client.get("/api/investigations/%d/report" % inv["id"]).json()["sections"]) == 21
    hits = client.get("/api/reference/search", params={"q": "diarrhoea"}).json()
    assert hits and hits[0]["key"] == "worldbank:TEST.FLAT"


def test_access_token_gate(client, monkeypatch):
    monkeypatch.setenv("CHI_ACCESS_TOKEN", "s3cret")
    assert client.get("/").status_code == 401
    assert client.get("/", auth=("anyone", "s3cret")).status_code == 200
    assert client.get("/api/health").status_code == 200


def test_every_generated_block_renders_on_stage_pages_and_in_the_report(client):
    from chi.pipeline.stages import ORDER
    inv = create(client)
    client.post("/investigations/%d/facts" % inv, data={"section": "context", "key": "history", "statement": "Mothers' group programme",
                                                        "provenance": "historical", "organisation": "An NGO", "period": "2017-2019"})
    provider_mod.set_provider(FakeProvider())
    for key in ORDER:
        client.post("/investigations/%d/stage/%s/run" % (inv, key))
        page = client.get("/investigations/%d/stage/%s" % (inv, key))
        assert page.status_code == 200, key
        assert "Generated analysis" in page.text and "Complete" in page.text, key
    curation = client.get("/investigations/%d/stage/intervention_curation" % inv).text
    assert "Comparison across criteria" in curation and "not rated" in curation and "Qualified human review" in curation
    assert "Not yet reviewed" in curation
    client.post("/investigations/%d/stage/intervention_curation/review" % inv,
                data={"reviewer": "Dr Reviewer", "role": "Public health specialist", "decision": "accepted_with_changes"})
    report = client.get("/investigations/%d/report" % inv)
    assert report.status_code == 200
    for expected in ["Intervention alternatives", "What must differ in this community", "Indicator framework", "Root cause analysis",
                     "reviewed by Dr Reviewer", "(verification)"]:
        assert expected in report.text, expected
    assert "Not yet produced" not in report.text


def test_unsafe_urls_and_foreign_evidence_links_are_refused(client):
    a = client.post("/api/investigations", json={"reported_concern": "A"}).json()["id"]
    b = client.post("/api/investigations", json={"reported_concern": "B"}).json()["id"]
    ev = client.post("/api/investigations/%d/evidence" % a, json={"kind": "news", "title": "Clip", "url": "javascript:alert(1)"}).json()
    assert "javascript:" not in client.get("/investigations/%d/evidence" % a).text
    r = client.post("/api/investigations/%d/facts" % b, json={"stage": "community_profile", "key": "language", "statement": "x", "evidence_id": ev["id"]})
    assert r.status_code == 400
