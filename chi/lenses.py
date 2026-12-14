"""The lenses: different ways of looking at one figure before trusting it.

    python -m chi.lenses            # prints a summary of what the lenses hold

Everything here is computed from files in the repository. Nothing is estimated, filled in or smoothed:
where a source has no value for a year, the comparison has no row for that year.

  differences   the same indicator as different owners publish it (a national survey, the government's own
                records, an international estimate), and how the gap moves over time, by reference window
                and by place
  trends        how far and how fast each indicator has moved, country by country
  policies      dated laws, policies and programmes, each with the source that states the date
  responses     what the linked indicator did before and after each policy began. A description of the
                series around a date, never evidence that the policy caused the change.

The site builder writes the result to data/lenses.json.
"""
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

from .config import ROOT, settings

TOTALS = ("SEX_BTSX", "RESIDENCEAREATYPE_TOTL", "TOTAL", "PREGNANCYSTATUS_TOTAL", "SEX_FMLE")
F5, T2, T10 = "Five years preceding the survey", "Two years preceding the survey", "Ten years preceding the survey"

# key: (source, code, title, unit, which direction is better, exact WHO dimensions or None)
INDICATORS = {
    "under5_mortality": ("worldbank", "SH.DYN.MORT", "Under-five mortality", "per 1,000 live births", "lower", None),
    "infant_mortality": ("worldbank", "SP.DYN.IMRT.IN", "Infant mortality", "per 1,000 live births", "lower", None),
    "neonatal_mortality": ("worldbank", "SH.DYN.NMRT", "Neonatal mortality", "per 1,000 live births", "lower", None),
    "maternal_mortality": ("worldbank", "SH.STA.MMRT", "Maternal mortality ratio", "per 100,000 live births", "lower", None),
    "life_expectancy": ("worldbank", "SP.DYN.LE00.IN", "Life expectancy at birth", "years", "higher", None),
    "fertility": ("worldbank", "SP.DYN.TFRT.IN", "Total fertility rate", "births per woman", None, None),
    "skilled_births": ("worldbank", "SH.STA.BRTC.ZS", "Births with a skilled attendant", "%", "higher", None),
    "facility_births": ("who_gho", "SRHINSTITUTIONALBIRTH", "Births in a health facility", "%", "higher", None),
    "antenatal_care": ("worldbank", "SH.STA.ANVC.ZS", "Antenatal care from a skilled provider", "%", "higher", None),
    "dtp3": ("who_gho", "WHS4_100", "DTP3 vaccination", "%", "higher", None),
    "measles1": ("who_gho", "WHS8_110", "Measles vaccination, first dose", "%", "higher", None),
    "measles2": ("who_gho", "MCV2", "Measles vaccination, second dose", "%", "higher", None),
    "pcv3": ("who_gho", "PCV3", "Pneumococcal vaccination", "%", "higher", None),
    "rotavirus": ("who_gho", "ROTAC", "Rotavirus vaccination", "%", "higher", None),
    "hepb3": ("who_gho", "WHS4_117", "Hepatitis B vaccination, third dose", "%", "higher", None),
    "stunting": ("who_gho", "NUTSTUNTINGPREV", "Child stunting (modelled)", "%", "lower", {"SEX": "SEX_BTSX"}),
    "wasting": ("worldbank", "SH.STA.WAST.ZS", "Child wasting", "%", "lower", None),
    "anaemia_women": ("worldbank", "SH.ANM.ALLW.ZS", "Anaemia in women 15-49 (modelled)", "%", "lower", None),
    "out_of_pocket_share": ("worldbank", "SH.XPD.OOPC.CH.ZS", "Out-of-pocket share of health spending", "%", "lower", None),
    "government_health_spending": ("worldbank", "SH.XPD.GHED.GD.ZS", "Government health spending", "% of GDP", "higher", None),
    "uhc_index": ("who_gho", "UHC_INDEX_REPORTED", "Universal health coverage index", "index 0-100", "higher", None),
    "open_defecation": ("worldbank", "SH.STA.ODFC.ZS", "People practising open defecation", "%", "lower", None),
    "basic_sanitation": ("worldbank", "SH.STA.BASS.ZS", "People with at least basic sanitation", "%", "higher", None),
    "basic_water": ("worldbank", "SH.H2O.BASW.ZS", "People with at least basic drinking water", "%", "higher", None),
    "tobacco_use": ("worldbank", "SH.PRV.SMOK", "Adults using tobacco", "%", "lower", None),
    "alcohol_per_capita": ("who_gho", "SA_0000001688", "Alcohol consumed per adult", "litres a year", "lower", {"SEX": "SEX_BTSX"}),
    "road_deaths": ("who_gho", "RS_198", "Road traffic deaths", "per 100,000 people", "lower", {"SEX": "SEX_BTSX"}),
    "tb_incidence": ("worldbank", "SH.TBS.INCD", "Tuberculosis incidence", "per 100,000 people", "lower", None),
    "tb_treatment_coverage": ("who_gho", "TB_1", "Tuberculosis treatment coverage", "%", "higher", None),
    "malaria_incidence": ("worldbank", "SH.MLR.INCD.P3", "Malaria incidence", "per 1,000 at risk", "lower", None),
    "hiv_prevalence": ("worldbank", "SH.DYN.AIDS.ZS", "HIV prevalence, ages 15-49", "%", "lower", None),
    "modern_contraception": ("worldbank", "SP.DYN.CONM.ZS", "Modern contraceptive use (married women)", "%", "higher", None),
    "adolescent_fertility": ("worldbank", "SP.ADO.TFRT", "Adolescent fertility", "births per 1,000 women 15-19", "lower", None),
    "child_marriage": ("worldbank", "SP.M18.2024.FE.ZS", "Women married before 18", "% of women 20-24", "lower", None),
    "clean_cooking_fuels": ("worldbank", "EG.CFT.ACCS.ZS", "Access to clean cooking fuels", "%", "higher", None),
    "electricity_access": ("worldbank", "EG.ELC.ACCS.ZS", "Access to electricity", "%", "higher", None),
    "physicians": ("worldbank", "SH.MED.PHYS.ZS", "Physicians", "per 1,000 people", "higher", None),
    "nurses": ("worldbank", "SH.MED.NUMW.P3", "Nurses and midwives", "per 1,000 people", "higher", None),
}
TRENDS = ["under5_mortality", "neonatal_mortality", "maternal_mortality", "life_expectancy", "fertility", "adolescent_fertility", "stunting",
          "anaemia_women", "dtp3", "measles1", "tb_incidence", "malaria_incidence", "hiv_prevalence", "out_of_pocket_share",
          "government_health_spending", "uhc_index", "open_defecation", "basic_sanitation", "basic_water", "tobacco_use", "road_deaths",
          "clean_cooking_fuels", "electricity_access", "physicians"]

# Where a country has its own national survey (DHS): (title, unit, survey code, survey window, international key or
# (source, code, dims), years the survey figure looks back to the middle of its window, note).
SURVEY_PAIRS = [
    ("Under-five mortality", "per 1,000 live births", "CM_ECMR_C_U5M", F5, "under5_mortality", 2, "The survey counts deaths over the five years before it; the international figure is for one calendar year, so the survey is matched to two years earlier."),
    ("Infant mortality", "per 1,000 live births", "CM_ECMR_C_IMR", F5, "infant_mortality", 2, ""),
    ("Neonatal mortality", "per 1,000 live births", "CM_ECMR_C_NNR", F5, "neonatal_mortality", 2, ""),
    ("Child stunting", "%", "CN_NUTS_C_HA2", None, "stunting", 0, "The international figure is a model fitted through every survey, so it is smoother than any one survey."),
    ("DTP3 vaccination", "%", "CH_VACC_C_DP3", None, "dtp3", 0, "The survey asks about children aged 12-23 months, who were vaccinated about a year earlier."),
    ("Measles vaccination, first dose", "%", "CH_VACC_C_MSL", None, "measles1", 0, ""),
    ("BCG vaccination", "%", "CH_VACC_C_BCG", None, ("who_gho", "WHS4_543", None), 0, ""),
    ("Total fertility rate", "births per woman", "FE_FRTR_W_TFR", None, "fertility", 1, "The survey covers the three years before it."),
    ("Adolescent fertility", "births per 1,000 women 15-19", "FE_FRTR_W_A15", None, "adolescent_fertility", 1, ""),
    ("Anaemia in women 15-49", "%", "AN_ANEM_W_ANY", None, ("who_gho", "NUTRITION_ANAEMIA_REPRODUCTIVEAGE_PREV", {"PREGNANCYSTATUS": "PREGNANCYSTATUS_TOTAL", "SEX": "SEX_FMLE"}), 0,
     "The survey measures blood haemoglobin in a sample of women; the international figure is a model."),
    ("Anaemia in children 6-59 months", "%", "CN_ANMC_C_ANY", None, ("worldbank", "SH.ANM.CHLD.ZS", None), 0, ""),
]
GOV_SURVEY = [("DTP3 vaccination", "CH_VACC_C_DP3", "DTPCV3"), ("Measles vaccination, first dose", "CH_VACC_C_MSL", "MCV1"), ("BCG vaccination", "CH_VACC_C_BCG", "BCG")]
ANTIGENS = [("DTPCV3", "DTP3 vaccination"), ("MCV1", "Measles vaccination, first dose"), ("BCG", "BCG vaccination"), ("MCV2", "Measles vaccination, second dose"),
            ("PCVC", "Pneumococcal vaccination"), ("HEPB3", "Hepatitis B vaccination, third dose")]
WINDOWS = [("Births with a skilled attendant", "RH_DELA_C_SKP"), ("Births in a health facility", "RH_DELP_C_DHF"), ("Antenatal care from a skilled provider", "RH_ANCP_W_SKP")]
PLACES = [("Child stunting", "%", "CN_NUTS_C_HA2", None), ("Under-five mortality (ten years before the survey)", "per 1,000 live births", "CM_ECMR_C_U5M", T10),
          ("Births in a health facility", "%", "RH_DELP_C_DHF", T2), ("Antenatal care from a skilled provider", "%", "RH_ANCP_W_SKP", T2),
          ("Children fully vaccinated (basic antigens)", "%", "CH_VACC_C_BAS", None), ("Anaemia in women 15-49", "%", "AN_ANEM_W_ANY", None),
          ("Anaemia in children 6-59 months", "%", "CN_ANMC_C_ANY", None), ("Modern contraceptive use (married women)", "%", "FP_CUSM_W_MOD", None),
          ("Women married before 18", "% of women 20-24", "MA_MBAY_W_B18", None), ("Households with improved sanitation", "%", "WS_TLET_H_IMP", None),
          ("Women who are literate", "%", "ED_LITR_W_LIT", None)]
# Vaccine introduction (WHO's code) -> the coverage series that shows its roll-out.
INTRO_COVERAGE = {"HEPB": ("HEPB3", "hepb3", "Hepatitis B vaccine"), "HIB": ("HIB3", None, "Hib vaccine"), "RUBELLA": ("RCV1", None, "Rubella vaccine"),
                  "IPV": ("IPV1", None, "Inactivated polio vaccine"), "MCV2": ("MCV2", "measles2", "Second dose of measles vaccine"),
                  "PNEUMO_CONJ": ("PCVC", "pcv3", "Pneumococcal vaccine"), "ROTAVIRUS": ("ROTAC", "rotavirus", "Rotavirus vaccine")}
LEVELS = ("national", "state", "provincial", "local", "international")


# --------------------------------------------------------------------------- reading the files
def _jsonl(path):
    out = {}
    if path.exists():
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(rec, dict) and rec.get("code"):
                        out[rec["code"]] = rec
    return out


def load_country(folder):
    ind = Path(folder) / "indicators"
    store = {name: _jsonl(ind / ("%s.jsonl" % name)) for name in ("worldbank", "who_gho", "who_immunization")}
    store["dhs"] = _jsonl(ind / "dhs_national.jsonl")
    store["dhs_sub"] = _jsonl(ind / "dhs_subnational.jsonl")
    store["intro"] = []
    path = Path(folder) / "vaccine_introductions.json"
    if path.exists():
        try:
            store["intro"] = json.loads(path.read_text()).get("introductions") or []
        except ValueError:
            pass
    return store


def points(ind, dims=None, by=None):
    """One national series as [(year, value)], or [] when the indicator has no single unambiguous series."""
    if not ind:
        return []
    cutoff = int(str(ind.get("retrieved") or "9999")[:4])           # sources publish projections; they are not observations
    obs = [o for o in ind.get("observations", []) if isinstance(o.get("value"), (int, float)) and o.get("year") and o["year"] <= cutoff]
    if dims is not None:
        obs = [o for o in obs if (o.get("dims") or {}) == dims]
    elif ind.get("source") == "who_gho":
        obs = [o for o in obs if not o.get("dims") or all(v in TOTALS[:3] for v in o["dims"].values())]
    if by is not None:
        obs = [o for o in obs if o.get("by") == by]
    elif ind.get("source") == "dhs":
        groups = {}
        for o in obs:
            groups.setdefault(o.get("by", ""), []).append(o)
        if len(groups) > 1:
            obs = max(groups.values(), key=lambda g: len({o["year"] for o in g}))
    by_year = {}
    for o in obs:
        by_year.setdefault(o["year"], []).append(o)
    if any(len(v) > 1 for v in by_year.values()):
        return []
    return sorted((y, v[0]["value"]) for y, v in by_year.items())


def indicator_points(store, key):
    spec = INDICATORS[key] if isinstance(key, str) else (key[0], key[1], "", "", None, key[2])
    return points(store[spec[0]].get(spec[1]), dims=spec[5])


# --------------------------------------------------------------------------- lens 1: differences
def compare(cid, group, indicator, unit, a, b, a_pts, b_pts, lag=0, note=""):
    """Rows where both sides have a value. `a` is the side nearer the country (its survey or its own records);
    the gap is how far `b` sits from it, as a percentage of `a`."""
    b_at = dict(b_pts)
    rows = []
    for year, av in a_pts:
        bv = b_at.get(year - lag)
        if bv is None or not av:
            continue
        rows.append([year, round(av, 2), round(bv, 2), round(100.0 * (bv - av) / av, 1)])
    if not rows:
        return None
    gaps = [abs(r[3]) for r in rows]
    worst = max(rows, key=lambda r: abs(r[3]))
    return {"id": cid, "group": group, "indicator": indicator, "unit": unit, "a": a, "b": b, "lag": lag, "note": note, "rows": rows,
            "n": len(rows), "median_gap": round(statistics.median(gaps), 1), "largest": [worst[0], worst[3]], "latest": rows[-1]}


def differences(store):
    out = {"comparisons": [], "windows": [], "places": None, "by_year": [], "has_survey": bool(store["dhs"])}
    add = lambda c: out["comparisons"].append(c) if c else None
    survey = {"label": "National survey (DHS)", "owner": "survey"}
    intl = lambda label: {"label": label, "owner": "international"}
    for title, unit, code, by, key, lag, note in SURVEY_PAIRS:
        add(compare("survey:" + code, "survey_vs_international", title, unit, survey, intl("International estimate"),
                    points(store["dhs"].get(code), by=by), indicator_points(store, key), lag, note))
    imm = store["who_immunization"]
    for antigen, title in ANTIGENS:
        since = lambda pts: [(y, v) for y, v in pts if y >= 2000]
        est = since(points(imm.get(antigen + ".WUENIC")))
        add(compare("admin:" + antigen, "government_vs_international", title, "%", {"label": "Government records (administrative)", "owner": "government"},
                    intl("WHO/UNICEF estimate"), since(points(imm.get(antigen + ".ADMIN"))), est, 0,
                    "Administrative coverage is doses given divided by the government's target population. It can pass 100% when that population is under-counted."))
        add(compare("official:" + antigen, "government_vs_international", title, "%", {"label": "Government's official figure", "owner": "government"},
                    intl("WHO/UNICEF estimate"), since(points(imm.get(antigen + ".OFFICIAL"))), est, 0, ""))
    for title, code, antigen in GOV_SURVEY:
        add(compare("gov-survey:" + antigen, "government_vs_survey", title, "%", survey, {"label": "Government records (administrative)", "owner": "government"},
                    points(store["dhs"].get(code)), points(imm.get(antigen + ".ADMIN")), 0,
                    "The survey asks families and reads vaccination cards; the government's figure comes from clinic records."))
    gho = store["who_gho"]
    add(compare("tb", "government_vs_international", "Tuberculosis cases in a year", "cases", {"label": "Cases the national programme reported", "owner": "government"},
                intl("WHO estimate of all cases"), points(gho.get("TB_c_newinc")), points(gho.get("TB_e_inc_num")), 0,
                "The gap is people estimated to have fallen ill who were not diagnosed or not reported."))
    for cid, title, unit, who_code, dims, wb_code, a_label, b_label, note in (
            ("le", "Life expectancy at birth", "years", "WHOSIS_000001", {"SEX": "SEX_BTSX"}, "SP.DYN.LE00.IN", "WHO Global Health Estimates", "UN Population Division (via World Bank)",
             "Two international bodies, two methods."),
            ("road", "Road traffic deaths", "per 100,000 people", "RS_198", {"SEX": "SEX_BTSX"}, "SH.STA.TRAF.P5", "WHO, current edition", "World Bank copy of an earlier WHO edition",
             "The same owner revised its estimates; the copy held elsewhere was not updated."),
            ("ncd", "Dying between 30 and 70 from the main chronic diseases", "%", "NCDMORT3070", {"AGEGROUP": "AGEGROUP_YEARS30-69", "SEX": "SEX_BTSX"}, "SH.DYN.NCOM.ZS",
             "WHO, current edition", "World Bank copy of an earlier WHO edition", "")):
        add(compare("intl:" + cid, "international_vs_international", title, unit, {"label": a_label, "owner": "international"}, {"label": b_label, "owner": "international"},
                    points(gho.get(who_code), dims=dims), points(store["worldbank"].get(wb_code)), 0, note))
    # The same survey, quoted with a different look-back window.
    for title, code in WINDOWS:
        two, five = dict(points(store["dhs"].get(code), by=T2)), dict(points(store["dhs"].get(code), by=F5))
        rows = [[y, two[y], five.get(y)] for y in sorted(two)]
        if rows:
            out["windows"].append({"indicator": title, "unit": "%", "columns": ["Births in the last 2 years", "Births in the last 5 years"], "rows": rows})
    five, ten = dict(points(store["dhs"].get("CM_ECMR_C_U5M"), by=F5)), dict(points(store["dhs"].get("CM_ECMR_C_U5M"), by=T10))
    if five:
        out["windows"].append({"indicator": "Under-five mortality", "unit": "per 1,000 live births", "columns": ["Deaths in the last 5 years", "Deaths in the last 10 years"],
                               "rows": [[y, five[y], ten.get(y)] for y in sorted(five)]})
    out["places"] = places(store)
    per_year = {}
    for c in out["comparisons"]:
        if c["group"] == "survey_vs_international":
            for year, _a, _b, rel in c["rows"]:
                per_year.setdefault(year, []).append(abs(rel))
    out["by_year"] = [[y, round(statistics.median(v), 1), len(v), round(max(v), 1)] for y, v in sorted(per_year.items())]
    return out


def places(store):
    """The latest survey's provincial values beside the national one: one national figure can hide a wide range."""
    rows, year, survey = [], None, ""
    for title, unit, code, by in PLACES:
        sub, nat = store["dhs_sub"].get(code), store["dhs"].get(code)
        if not sub:
            continue
        obs = [o for o in sub["observations"] if isinstance(o.get("value"), (int, float)) and o.get("group") == "Region" and (by is None or o.get("by") == by)]
        if not obs:
            continue
        latest = max(o["year"] for o in obs)
        cur = [o for o in obs if o["year"] == latest]
        provinces = [o for o in cur if "province" in (o.get("label") or "").lower()] or cur
        values = sorted(((o["label"].replace(" province", ""), o["value"]) for o in provinces), key=lambda x: x[1])
        if len(values) < 2:
            continue
        national = dict(points(nat, by=by if by != T10 else T10)).get(latest) if nat else None
        low, high = values[0], values[-1]
        rows.append({"indicator": title, "unit": unit, "national": national, "low": list(low), "high": list(high),
                     "ratio": round(high[1] / low[1], 1) if low[1] else None, "values": [list(v) for v in values]})
        year, survey = latest, cur[0].get("survey") or ""
    return {"year": year, "survey": survey, "rows": rows} if rows else None


# --------------------------------------------------------------------------- lens 2: trends
def trends(stores):
    out = []
    for key in TRENDS:
        _source, _code, title, unit, better, _dims = INDICATORS[key]
        per = {}
        for iso3, store in stores.items():
            pts = [(y, v) for y, v in indicator_points(store, key) if y >= 1990]
            if len(pts) < 2:
                continue
            first = next((p for p in pts if p[0] >= 2000), pts[0])
            last = pts[-1]
            if last[0] <= first[0]:
                continue
            span = last[0] - first[0]
            entry = {"points": [[y, round(v, 2)] for y, v in pts], "first": [first[0], round(first[1], 2)], "last": [last[0], round(last[1], 2)],
                     "change": round(last[1] - first[1], 2), "per_year": round((last[1] - first[1]) / span, 3)}
            if first[1]:
                entry["change_pct"] = round(100.0 * (last[1] - first[1]) / first[1], 1)
            if first[1] > 0 and last[1] > 0:
                entry["annual_pct"] = round(100.0 * ((last[1] / first[1]) ** (1.0 / span) - 1), 2)
            per[iso3] = entry
        if len(per) >= 2:
            order = sorted(per, key=lambda c: per[c]["last"][1], reverse=(better == "higher"))
            for rank, iso3 in enumerate(order, 1):
                per[iso3]["rank"] = rank
            out.append({"key": key, "title": title, "unit": unit, "better": better, "source": INDICATORS[key][0], "countries": per})
    return out


# --------------------------------------------------------------------------- lens 3 and 4: policies, and what the data did
def _near(pts, year, tolerance, before=None, after=None):
    best = None
    for y, v in pts:
        if abs(y - year) > tolerance or (before is not None and y >= before) or (after is not None and y <= after):
            continue
        if best is None or abs(y - year) < abs(best[0] - year):
            best = (y, v)
    return best


def is_smoothed(pts, start):
    """True when the series around a date is a fitted trend rather than separate measurements: every year is
    present and each year's step is almost the same as the last. Such a series cannot show a turn in one year."""
    window = [(y, v) for y, v in pts if start - 6 <= y <= start + 6]
    if len(window) < 8 or any(b[0] - a[0] != 1 for a, b in zip(window, window[1:])):
        return False
    steps = [b[1] - a[1] for a, b in zip(window, window[1:])]
    bends = [abs(b - a) for a, b in zip(steps, steps[1:])]
    typical = sum(abs(x) for x in steps) / len(steps)
    return max(bends) <= max(0.12 * typical, 1e-9)


def response(pts, start, better):
    """What a series did in the five years before a date and the five and ten years after it."""
    # The baseline is the last figure from before the measure began (up to three years earlier), so that nothing
    # which happened after the start is counted as "before". Only if there is none: the first figure within a year after.
    earlier = [p for p in pts if start - 3 <= p[0] <= start]
    later = [p for p in pts if start < p[0] <= start + 1]
    at = earlier[-1] if earlier else (later[0] if later else None)
    if not at:
        return None
    floor = max(at[0], start)
    prior, five, ten = _near(pts, at[0] - 5, 2, before=at[0]), _near(pts, start + 5, 2, after=floor), _near(pts, start + 10, 2, after=floor)
    out = {"at": [at[0], round(at[1], 2)], "baseline": "at the start" if at[0] == start else ("last figure before the start" if at[0] < start else "first figure after the start"), "before": None, "after5": None, "after10": None, "before_rate": None, "after_rate": None, "verdict": "not enough data",
           "smoothed": is_smoothed(pts, start)}
    if prior:
        out["before"] = [prior[0], round(prior[1], 2)]
        out["before_rate"] = round((at[1] - prior[1]) / (at[0] - prior[0]), 3)
    if five:
        out["after5"] = [five[0], round(five[1], 2)]
        out["after_rate"] = round((five[1] - at[1]) / (five[0] - at[0]), 3)
    if ten and (not five or ten[0] > five[0]):
        out["after10"] = [ten[0], round(ten[1], 2)]
    if out["after_rate"] is None:
        out["verdict"] = "too recent to tell" if start + 3 > (pts[-1][0] if pts else 0) else "not enough data"
        return out
    sign = -1 if better == "lower" else 1
    after, before = sign * out["after_rate"], (sign * out["before_rate"]) if out["before_rate"] is not None else None
    scale = max(abs(at[1]) * 0.004, 0.02)                        # a change smaller than this a year is treated as flat
    if before is None:
        out["verdict"] = "improved after" if after > scale else ("worsened after" if after < -scale else "little change after")
    elif after > scale and after > before + scale:
        out["verdict"] = "improved faster after"
    elif after > scale and after < before - scale:
        out["verdict"] = "improved more slowly after"
    elif after > scale:
        out["verdict"] = "improved at about the same pace"
    elif after < -scale:
        out["verdict"] = "worsened after"
    else:
        out["verdict"] = "little change after"
    return out


def load_policies(folder=None):
    """Curated entries. Each must name the page that states its date; an entry without one is left out."""
    out, seen = [], set()
    folder = Path(folder or ROOT / "data" / "policies")
    for path in sorted(folder.glob("*.json")) if folder.exists() else []:
        try:
            entries = json.loads(path.read_text())
        except ValueError:
            continue
        for e in entries if isinstance(entries, list) else []:
            if not isinstance(e, dict):
                continue
            year = e.get("year_adopted")
            if not (e.get("id") and e.get("title") and isinstance(year, int) and str(e.get("source_url", "")).startswith("http")):
                continue
            if e["id"] in seen:
                continue
            seen.add(e["id"])
            started = e.get("year_started") if isinstance(e.get("year_started"), int) else None
            out.append({"id": e["id"], "country": e.get("country", ""), "title": e["title"], "kind": e.get("kind", "policy"),
                        "level": e.get("level") if e.get("level") in LEVELS else "national", "year": year, "started": started,
                        "summary": e.get("summary", ""), "indicators": [k for k in e.get("indicators") or [] if k in INDICATORS],
                        "source_url": e["source_url"], "source_title": e.get("source_title", ""), "source_type": e.get("source_type", ""),
                        "evidence": e.get("evidence", ""), "origin": "curated",
                        "link_check": e.get("link_check") if isinstance(e.get("link_check"), dict) else None})
    return out


def introductions(stores):
    """Vaccines added to the national schedule: a dated decision whose roll-out the coverage series shows year by year."""
    out = []
    for iso3, store in stores.items():
        for intro in store["intro"]:
            link = INTRO_COVERAGE.get(intro.get("antigen"))
            if not link or intro["year"] < 1990:
                continue
            series = points(store["who_immunization"].get(link[0] + ".WUENIC"))
            after = [(y, v) for y, v in series if y >= intro["year"]]
            reach = lambda level: next((y - intro["year"] for y, v in after if v >= level), None)
            out.append({"id": "%s-vaccine-%s-%d" % (iso3.lower(), link[0].lower(), intro["year"]), "country": iso3,
                        "title": "%s added to the national immunisation schedule" % link[2], "vaccine": link[2], "kind": "programme", "level": "national",
                        "year": intro["year"], "started": None, "summary": "The year the vaccine entered the national schedule, as reported to WHO.",
                        "indicators": [link[1]] if link[1] else [], "source_url": "https://immunizationdata.who.int/",
                        "source_title": "WHO Immunization Data portal: vaccine introduction", "source_type": "international_body",
                        "evidence": "Year of introduction into the national schedule in WHO's database.", "origin": "who_immunization",
                        "rollout": {"points": [[y, v] for y, v in after], "years_to_80": reach(80), "years_to_90": reach(90),
                                    "latest": list(after[-1]) if after else None}})
    return out


def policies(stores, folder=None):
    curated, intros = load_policies(folder), introductions(stores)
    # A vaccine introduction that the curated list also holds is one event: keep the curated entry, with the roll-out.
    kept = []
    for i in intros:
        twin = next((c for c in curated if c["country"] == i["country"] and abs(c["year"] - i["year"]) <= 1 and i["indicators"]
                     and i["indicators"][0] in c["indicators"]), None)
        if twin:
            twin["rollout"], twin["vaccine"] = i["rollout"], i["vaccine"]
        else:
            kept.append(i)
    entries = curated + kept
    for e in entries:
        store = stores.get(e["country"])
        e["lag"] = (e["started"] - e["year"]) if e.get("started") and e["started"] >= e["year"] else None
        e["responses"] = []
        if not store:
            continue
        start = e.get("started") or e["year"]
        if e["origin"] != "curated" or e.get("rollout"):
            continue                    # a new vaccine starts from nothing, so its roll-out is the measure, not a before-and-after
        if e["level"] not in ("national", "international"):
            e["no_local_series"] = True  # the repository holds national series only: a state's measure is not set against the whole country's figure
            continue
        for key in e["indicators"]:
            pts = indicator_points(store, key)
            r = response(pts, start, INDICATORS[key][4]) if pts else None
            if r:
                e["responses"].append(dict(r, key=key, title=INDICATORS[key][2], unit=INDICATORS[key][3], better=INDICATORS[key][4],
                                           points=[[y, round(v, 2)] for y, v in pts if start - 12 <= y <= start + 14]))
    # A global framework, and how many years later each country's own measure on the same subject came.
    # Only frameworks about one subject: a broad agenda shares an indicator with almost everything, which would say nothing.
    world = [e for e in entries if e["level"] == "international" and 0 < len(e["indicators"]) <= 4]
    for w in world:
        followers = []
        for e in entries:
            if e["level"] != "international" and e["origin"] == "curated" and set(e["indicators"]) & set(w["indicators"]) and e["year"] >= w["year"]:
                followers.append({"id": e["id"], "country": e["country"], "title": e["title"], "year": e["year"], "lag": e["year"] - w["year"]})
        w["followers"] = sorted(followers, key=lambda f: (f["lag"], f["country"]))[:12]
    return sorted(entries, key=lambda e: (e["country"], e["year"], e["id"]))


# --------------------------------------------------------------------------- everything
def build(reference_dir=None, policy_dir=None):
    root = Path(reference_dir or settings.reference_dir)
    stores, names = {}, {}
    for folder in sorted(d for d in root.iterdir() if d.is_dir() and (d / "manifest.json").exists()) if root.exists() else []:
        if not (folder / "indicators").exists():
            continue
        stores[folder.name] = load_country(folder)
        try:
            names[folder.name] = json.loads((folder / "manifest.json").read_text()).get("country_name") or folder.name
        except ValueError:
            names[folder.name] = folder.name
    entries = policies(stores, policy_dir)
    return {"schema": 1, "built": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "primary": settings.country, "countries": names,
            "differences": {iso3: differences(store) for iso3, store in stores.items()},
            "trends": trends(stores), "policies": entries,
            "indicators": {k: {"title": v[2], "unit": v[3], "better": v[4]} for k, v in INDICATORS.items()}}


def main(argv=None):
    data = build()
    for iso3, d in data["differences"].items():
        groups = {}
        for c in d["comparisons"]:
            groups[c["group"]] = groups.get(c["group"], 0) + 1
        print("%s  comparisons %s  windows %d  places %s" % (iso3, groups, len(d["windows"]), len(d["places"]["rows"]) if d["places"] else 0))
    print("trends: %d indicators" % len(data["trends"]))
    by = {}
    for e in data["policies"]:
        by[e["country"]] = by.get(e["country"], 0) + 1
    print("policies:", by, "| with a measured response:", sum(1 for e in data["policies"] if e["responses"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
