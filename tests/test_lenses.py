"""The lenses must describe the data as it is: no filled-in years, no figure without its source, no claim of cause."""
import json
from pathlib import Path

import pytest

from chi import lenses, site
from chi.reference import wiise

ROOT = Path(__file__).parent.parent
A, B = {"label": "Survey", "owner": "survey"}, {"label": "Estimate", "owner": "international"}


def ind(source, values, retrieved="2026-01-01", **extra):
    return dict({"source": source, "code": "X", "retrieved": retrieved, "observations": [dict({"year": y, "value": v}, **(d or {})) for y, v, d in values]}, **extra)


# --------------------------------------------------------------------------- differences
def test_a_comparison_has_a_row_only_where_both_owners_have_a_figure():
    c = lenses.compare("x", "survey_vs_international", "Thing", "%", A, B, [(2001, 50.0), (2006, 40.0), (2011, 30.0)], [(2001, 45.0), (2011, 33.0)])
    assert c["rows"] == [[2001, 50.0, 45.0, -10.0], [2011, 30.0, 33.0, 10.0]]           # 2006 has no estimate, so no row and no interpolation
    assert c["n"] == 2 and c["median_gap"] == 10.0 and c["latest"] == [2011, 30.0, 33.0, 10.0] and c["largest"][1] in (-10.0, 10.0)
    assert lenses.compare("x", "g", "Thing", "%", A, B, [(2001, 50.0)], [(1990, 1.0)]) is None


def test_a_survey_that_looks_back_is_matched_to_the_earlier_year():
    c = lenses.compare("x", "g", "Mortality", "per 1,000", A, B, [(2022, 33.0)], [(2020, 29.7), (2022, 27.1)], lag=2)
    assert c["rows"] == [[2022, 33.0, 29.7, -10.0]] and c["lag"] == 2


def test_projections_and_ambiguous_series_are_not_treated_as_observations():
    projected = ind("who_gho", [(2020, 10, None), (2025, 9, None), (2030, 8, None)], retrieved="2026-12-01")
    assert lenses.points(projected) == [(2020, 10), (2025, 9)]                            # 2030 is a projection, not a measurement
    by_sex = ind("who_gho", [(2020, 10, {"dims": {"SEX": "SEX_BTSX"}}), (2020, 12, {"dims": {"SEX": "SEX_MLE"}})])
    assert lenses.points(by_sex) == [(2020, 10)] and lenses.points(by_sex, dims={"SEX": "SEX_MLE"}) == [(2020, 12)]
    two_windows = ind("dhs", [(2016, 64.7, {"by": lenses.T2}), (2016, 58.0, {"by": lenses.F5}), (2022, 80.1, {"by": lenses.T2})])
    assert lenses.points(two_windows, by=lenses.F5) == [(2016, 58.0)] and lenses.points(two_windows, by=lenses.T2) == [(2016, 64.7), (2022, 80.1)]
    clash = ind("worldbank", [(2020, 1, None), (2020, 2, None)])
    assert lenses.points(clash) == [] and lenses.points(None) == []


def store(**kw):
    base = {"worldbank": {}, "who_gho": {}, "who_immunization": {}, "dhs": {}, "dhs_sub": {}, "intro": []}
    base.update(kw)
    return base


def test_government_records_are_set_beside_the_international_estimate_and_the_survey():
    imm = {"DTPCV3.ADMIN": ind("who_immunization", [(1995, 70.0, None), (2016, 81.5, None), (2022, 95.0, None)]),
           "DTPCV3.OFFICIAL": ind("who_immunization", [(2016, 87.4, None), (2022, 90.0, None)]),
           "DTPCV3.WUENIC": ind("who_immunization", [(1995, 60.0, None), (2016, 87.0, None), (2022, 90.0, None)])}
    dhs = {"CH_VACC_C_DP3": ind("dhs", [(2016, 85.9, None), (2022, 89.1, None)])}
    d = lenses.differences(store(who_immunization=imm, dhs=dhs))
    by_id = {c["id"]: c for c in d["comparisons"]}
    assert by_id["admin:DTPCV3"]["rows"] == [[2016, 81.5, 87.0, 6.7], [2022, 95.0, 90.0, -5.3]]          # years before 2000 are left out
    assert by_id["official:DTPCV3"]["median_gap"] < 1 and by_id["admin:DTPCV3"]["a"]["owner"] == "government"
    assert by_id["gov-survey:DTPCV3"]["rows"][-1] == [2022, 89.1, 95.0, 6.6] and d["has_survey"]


def test_places_show_the_range_a_national_figure_hides():
    sub = {"CN_NUTS_C_HA2": {"code": "CN_NUTS_C_HA2", "observations": [
        {"year": 2022, "group": "Region", "label": "Bagmati province", "value": 17.6, "survey": "NP2022DHS"},
        {"year": 2022, "group": "Region", "label": "Karnali province", "value": 35.8, "survey": "NP2022DHS"},
        {"year": 2022, "group": "Region", "label": "Mountain", "value": 41.7, "survey": "NP2022DHS"},
        {"year": 2016, "group": "Region", "label": "Province 6", "value": 54.5, "survey": "NP2016DHS"}]}}
    nat = {"CN_NUTS_C_HA2": ind("dhs", [(2016, 35.8, None), (2022, 24.8, None)])}
    p = lenses.places(store(dhs_sub=sub, dhs=nat))
    row = p["rows"][0]
    assert p["year"] == 2022 and row["national"] == 24.8 and row["low"] == ["Bagmati", 17.6] and row["high"] == ["Karnali", 35.8] and row["ratio"] == 2.0
    assert lenses.places(store()) is None


# --------------------------------------------------------------------------- trends
def test_trends_run_from_the_first_figure_since_2000_and_rank_by_what_is_better():
    wb = lambda pts: {"worldbank": {"SH.DYN.MORT": ind("worldbank", [(y, v, None) for y, v in pts])}}
    out = lenses.trends({"AAA": store(**wb([(1995, 120), (2000, 100), (2020, 50)])), "BBB": store(**wb([(2000, 40), (2020, 30)])), "CCC": store(**wb([(2020, 9)]))})
    t = next(x for x in out if x["key"] == "under5_mortality")
    assert set(t["countries"]) == {"AAA", "BBB"}                                           # one point is not a trend
    a = t["countries"]["AAA"]
    assert a["first"] == [2000, 100] and a["last"] == [2020, 50] and a["change_pct"] == -50.0 and a["per_year"] == -2.5 and a["annual_pct"] == -3.41
    assert t["countries"]["BBB"]["rank"] == 1 and a["rank"] == 2 and len(a["points"]) == 3     # lower mortality ranks first


# --------------------------------------------------------------------------- policy against data
def test_response_describes_before_and_after_without_filling_gaps():
    rising = [(2000, 10), (2005, 20), (2010, 60), (2015, 90)]
    r = lenses.response(rising, 2005, "higher")
    assert r["before"] == [2000, 10] and r["at"] == [2005, 20] and r["after5"] == [2010, 60] and r["after10"] == [2015, 90]
    assert r["before_rate"] == 2.0 and r["after_rate"] == 8.0 and r["verdict"] == "improved faster after"
    assert lenses.response([(2000, 50), (2005, 40), (2010, 38)], 2005, "lower")["verdict"] == "improved more slowly after"
    assert lenses.response([(2000, 50), (2005, 40), (2010, 45)], 2005, "lower")["verdict"] == "worsened after"
    assert lenses.response([(2005, 40), (2010, 30)], 2005, "lower")["verdict"] == "improved after"          # nothing before: says so by omission
    assert lenses.response([(2000, 10), (2024, 20)], 2024, "higher")["verdict"] == "too recent to tell"
    assert lenses.response([(1990, 1), (1991, 2)], 2010, "higher") is None                                  # no figure near the start year


def test_a_policy_without_a_dated_source_is_left_out(tmp_path):
    good = {"id": "tst-a-2005", "country": "TST", "title": "Free delivery", "kind": "programme", "level": "national", "year_adopted": 2005, "year_started": 2009,
            "summary": "s", "indicators": ["facility_births", "not_a_real_key"], "source_url": "https://example.org/act", "source_title": "Act", "source_type": "government", "evidence": "e"}
    (tmp_path / "x.json").write_text(json.dumps([good, dict(good, id="no-source", source_url=""), dict(good, id="no-year", year_adopted=None), dict(good), "junk"]))
    (tmp_path / "broken.json").write_text("{not json")
    got = lenses.load_policies(tmp_path)
    assert [e["id"] for e in got] == ["tst-a-2005"]                                   # no source, no year and the duplicate are all dropped
    assert got[0]["indicators"] == ["facility_births"] and got[0]["started"] == 2009 and got[0]["year"] == 2005
    assert lenses.load_policies(tmp_path / "missing") == []


def test_policies_carry_the_lag_the_response_and_who_followed_a_global_framework(tmp_path):
    entries = [{"id": "wld-fctc-2003", "country": "WLD", "title": "Tobacco convention", "kind": "treaty", "level": "international", "year_adopted": 2003, "indicators": ["tobacco_use"], "source_url": "https://example.org/fctc"},
               {"id": "tst-tobacco-2011", "country": "TST", "title": "Tobacco act", "kind": "law", "level": "national", "year_adopted": 2011, "year_started": 2012, "indicators": ["tobacco_use"], "source_url": "https://example.org/act"}]
    (tmp_path / "p.json").write_text(json.dumps(entries))
    smoke = {"worldbank": {"SH.PRV.SMOK": ind("worldbank", [(2007, 40, None), (2012, 36, None), (2017, 28, None), (2022, 24, None)])}}
    out = {e["id"]: e for e in lenses.policies({"TST": store(**smoke)}, tmp_path)}
    act = out["tst-tobacco-2011"]
    assert act["lag"] == 1 and act["responses"][0]["key"] == "tobacco_use" and act["responses"][0]["verdict"] == "improved faster after"
    assert act["responses"][0]["at"] == [2012, 40 - 4] and act["responses"][0]["better"] == "lower"
    assert out["wld-fctc-2003"]["followers"] == [{"id": "tst-tobacco-2011", "country": "TST", "title": "Tobacco act", "year": 2011, "lag": 8}]


def test_a_vaccine_roll_out_is_measured_from_the_year_it_was_introduced():
    imm = {"PCVC.WUENIC": ind("who_immunization", [(2015, 14, None), (2016, 46, None), (2017, 80, None), (2018, 82, None), (2024, 94, None)])}
    out = lenses.introductions({"TST": store(who_immunization=imm, intro=[{"antigen": "PNEUMO_CONJ", "name": "PCV", "year": 2015}, {"antigen": "COVID19", "name": "c", "year": 2024},
                                                                          {"antigen": "HEPB", "name": "old", "year": 1985}])})
    assert len(out) == 1 and out[0]["id"] == "tst-vaccine-pcvc-2015" and out[0]["indicators"] == ["pcv3"]
    assert out[0]["rollout"]["years_to_80"] == 2 and out[0]["rollout"]["years_to_90"] == 9 and out[0]["rollout"]["latest"] == [2024, 94]
    done = lenses.policies({"TST": store(who_immunization=imm, intro=[{"antigen": "PNEUMO_CONJ", "name": "PCV", "year": 2015}])}, Path("/nonexistent"))
    assert done[0]["responses"] == []                                                # a roll-out from zero is not a before-and-after


# --------------------------------------------------------------------------- the files on the site
def test_the_site_carries_the_lenses_and_survives_a_fault_in_them(tmp_path, monkeypatch):
    site.build(tmp_path / "a", tmp_path / "none")
    data = json.loads((tmp_path / "a" / "data" / "lenses.json").read_text())
    assert data["primary"] == "TST" and "TST" in data["differences"] and isinstance(data["trends"], list) and not data.get("error")
    shell = (tmp_path / "a" / "index.html").read_text()
    assert 'href="#/lenses"' in shell and 'id="view-lenses"' in shell
    js = (ROOT / "chi" / "web" / "static" / "site.js").read_text()
    assert "do not show that the measure caused the change" in js                    # the caveat travels with the charts

    def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(site.lenses, "build", broken)
    site.build(tmp_path / "b", tmp_path / "none")
    assert "boom" in json.loads((tmp_path / "b" / "data" / "lenses.json").read_text())["error"] and (tmp_path / "b" / "index.html").exists()


def test_every_curated_policy_in_the_repository_names_its_source():
    folder = ROOT / "data" / "policies"
    raw = [e for p in sorted(folder.glob("*.json")) for e in json.loads(p.read_text())]
    kept = lenses.load_policies(folder)
    assert len(kept) == len(raw), "an entry in data/policies is missing its id, title, year or source"
    for e in kept:
        assert e["source_url"].startswith("https://") and 1900 < e["year"] <= 2100 and e["level"] in lenses.LEVELS and e["country"]
        assert "wikipedia.org" not in e["source_url"]


# --------------------------------------------------------------------------- the harvester
ROWS = [{"YEAR": 2022, "ANTIGEN": "DTPCV3", "ANTIGEN_DESCRIPTION": "DTP-containing vaccine, 3rd dose", "COVERAGE_CATEGORY": "ADMIN", "TARGET_NUMBER": 520049.0, "DOSES": 494843.0, "COVERAGE": 95.0},
        {"YEAR": 2022, "ANTIGEN": "DTPCV3", "ANTIGEN_DESCRIPTION": "DTP-containing vaccine, 3rd dose", "COVERAGE_CATEGORY": "WUENIC", "TARGET_NUMBER": None, "DOSES": None, "COVERAGE": 90.0},
        {"YEAR": 2021, "ANTIGEN": "DTPCV3", "ANTIGEN_DESCRIPTION": "DTP-containing vaccine, 3rd dose", "COVERAGE_CATEGORY": "ADMIN", "TARGET_NUMBER": None, "DOSES": None, "COVERAGE": None},
        {"YEAR": 2022, "ANTIGEN": "FLU_PW", "ANTIGEN_DESCRIPTION": "Influenza", "COVERAGE_CATEGORY": "ADMIN", "COVERAGE": 10.0},
        {"YEAR": 2022, "ANTIGEN": "DTPCV3", "ANTIGEN_DESCRIPTION": "x", "COVERAGE_CATEGORY": "HPV", "COVERAGE": 10.0}]


def test_reported_coverage_keeps_who_reported_it_and_the_doses_behind_it():
    series = wiise.coverage_series("TST", ROWS, "2026-12-14")
    assert [s["code"] for s in series] == ["DTPCV3.ADMIN", "DTPCV3.WUENIC"]
    admin = series[0]
    assert admin["owner"] == "government" and series[1]["owner"] == "international" and admin["source"] == "who_immunization"
    assert admin["observations"] == [{"year": 2022, "value": 95.0, "doses": 494843, "target": 520049}] and "government" in admin["name"]
    intro = wiise.introductions("TST", [{"ANTIGEN": "HEPB", "ANTIGEN_NAME": "Hepatitis B vaccine", "YEAR_INTRO_NATIONAL": "2005"},
                                        {"ANTIGEN": "X", "ANTIGEN_NAME": "x", "YEAR_INTRO_NATIONAL": None}, {"ANTIGEN": "Y", "YEAR_INTRO_NATIONAL": "n/a"}], "2026-12-14")
    assert intro["introductions"] == [{"antigen": "HEPB", "name": "Hepatitis B vaccine", "year": 2005}]


def test_a_source_that_does_not_answer_leaves_the_file_as_it_was(monkeypatch, tmp_path):
    held = tmp_path / "TST" / "indicators" / "who_immunization.jsonl"
    held.parent.mkdir(parents=True)
    held.write_text('{"code": "kept"}\n')

    def down(*a, **k):
        raise RuntimeError("WHO immunisation data did not answer: timed out")
    monkeypatch.setattr(wiise, "get", down)
    assert wiise.main(["--iso3", "TST", "--out", str(tmp_path)]) == 0 and held.read_text() == '{"code": "kept"}\n'
    monkeypatch.setattr(wiise, "get", lambda view, params, retries=5: ROWS if view == "MT_AD_COV_LONG" else [])
    assert wiise.main(["--iso3", "TST", "--out", str(tmp_path)]) == 0
    assert [json.loads(l)["code"] for l in held.read_text().splitlines()] == ["DTPCV3.ADMIN", "DTPCV3.WUENIC"]
    manifest = json.loads((tmp_path / "TST" / "manifest.json").read_text())
    assert manifest["sources"]["who_immunization"]["government_reported_series"] == 1


def test_a_smoothed_series_is_flagged_and_a_state_measure_is_not_set_against_a_national_figure(tmp_path):
    straight = [(y, 60.0 - 2.5 * (y - 2005)) for y in range(2005, 2024)]
    assert lenses.is_smoothed(straight, 2014) and lenses.response(straight, 2014, "lower")["smoothed"] is True
    measured = [(2006, 49.3), (2011, 40.5), (2016, 35.8), (2022, 24.8)]
    assert lenses.is_smoothed(measured, 2011) is False                                   # separate surveys, not a fitted line
    bent = [(y, 60.0 - 1.0 * (y - 2005) if y <= 2014 else 51.0 - 5.0 * (y - 2014)) for y in range(2005, 2024)]
    assert lenses.is_smoothed(bent, 2014) is False
    entries = [{"id": "tst-state-2011", "country": "TST", "title": "State scheme", "level": "state", "year_adopted": 2011, "indicators": ["out_of_pocket_share"], "source_url": "https://example.org/s"}]
    (tmp_path / "p.json").write_text(json.dumps(entries))
    oop = {"worldbank": {"SH.XPD.OOPC.CH.ZS": ind("worldbank", [(y, 60.0, None) for y in range(2005, 2020)])}}
    out = lenses.policies({"TST": store(**oop)}, tmp_path)
    assert out[0]["responses"] == [] and out[0]["no_local_series"] is True


def test_one_vaccine_introduction_is_listed_once_with_its_roll_out(tmp_path):
    entries = [{"id": "tst-pcv-2015", "country": "TST", "title": "PCV introduced", "level": "national", "year_adopted": 2015, "indicators": ["pcv3"], "source_url": "https://example.org/pcv"},
               {"id": "wld-agenda", "country": "WLD", "title": "Broad agenda", "level": "international", "year_adopted": 2000,
                "indicators": ["pcv3", "stunting", "tobacco_use", "under5_mortality", "maternal_mortality"], "source_url": "https://example.org/a"}]
    (tmp_path / "p.json").write_text(json.dumps(entries))
    imm = {"PCVC.WUENIC": ind("who_immunization", [(2015, 14, None), (2017, 80, None), (2024, 94, None)])}
    out = lenses.policies({"TST": store(who_immunization=imm, intro=[{"antigen": "PNEUMO_CONJ", "name": "PCV", "year": 2015}])}, tmp_path)
    tst = [e for e in out if e["country"] == "TST"]
    assert [e["id"] for e in tst] == ["tst-pcv-2015"] and tst[0]["rollout"]["years_to_80"] == 2 and tst[0]["responses"] == []
    assert tst[0]["vaccine"] == "Pneumococcal vaccine"                                # so it lines up with the same vaccine in other countries
    assert "followers" not in next(e for e in out if e["country"] == "WLD")            # a broad agenda is not read as the cause of everything


def test_the_baseline_is_the_last_figure_before_a_measure_began_not_one_after_it():
    """Regression: with surveys five years apart, the survey two years after the start was once labelled as the start."""
    surveys = [(2001, 10.9), (2006, 18.7), (2011, 36.0), (2014, 55.6), (2019, 77.2)]
    r = lenses.response(surveys, 2009, "higher")
    assert r["at"] == [2006, 18.7] and r["baseline"] == "last figure before the start" and r["before"] == [2001, 10.9]
    assert r["after5"] == [2014, 55.6] and r["after10"] == [2019, 77.2] and r["before_rate"] == 1.56 and r["after_rate"] == 4.613      # (55.6 - 18.7) over the 8 years 2006-2014
    assert lenses.response([(2010, 5.0), (2015, 9.0)], 2009, "higher")["baseline"] == "first figure after the start"
    assert lenses.response(surveys, 2011, "higher")["baseline"] == "at the start"
    assert lenses.response([(2014, 5.0)], 2009, "higher") is None                    # nothing near enough to stand as a baseline
