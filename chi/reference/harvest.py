"""Harvest the country reference corpus from public sources.

Standard library only, so it runs in CI without installing the application.

    python -m chi.reference.harvest --iso3 NPL --dhs NP --name Nepal

Nothing here is generated or estimated by this project. Every record is copied
from the named source with its code, URL and retrieval date, and anything a
source did not return is listed in the manifest rather than filled in.

Sources
-------
worldbank   World Bank Open Data indicators API (annual series, 1990 onward)
who_gho     WHO Global Health Observatory OData API
dhs         The DHS Program indicator API (survey estimates, national and subnational)
europepmc   Europe PMC REST API (MEDLINE records with the country in the title)
"""
import argparse
import concurrent.futures
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "community-health-intelligence-harvester/0.1 (public health reference corpus)"

# World Bank indicator codes. Demography, mortality, service coverage, nutrition,
# disease burden, financing, workforce, WASH, education, poverty, migration.
WORLD_BANK = """
SP.POP.TOTL SP.POP.GROW SP.POP.0014.TO.ZS SP.POP.65UP.TO.ZS SP.URB.TOTL.IN.ZS SP.RUR.TOTL.ZS
SP.DYN.LE00.IN SP.DYN.LE00.FE.IN SP.DYN.LE00.MA.IN SP.DYN.TFRT.IN SP.DYN.CBRT.IN SP.DYN.CDRT.IN
SP.ADO.TFRT SM.POP.NETM BX.TRF.PWKR.DT.GD.ZS
SH.STA.MMRT SH.DYN.MORT SP.DYN.IMRT.IN SH.DYN.NMRT SH.STA.BRTC.ZS SH.STA.ANVC.ZS SP.DYN.CONU.ZS
SP.DYN.CONM.ZS SH.IMM.MEAS SH.IMM.IDPT SH.IMM.HEPB
SH.STA.STNT.ZS SH.STA.WAST.ZS SH.STA.MALN.ZS SH.STA.OWGH.ZS SH.ANM.CHLD.ZS SH.ANM.ALLW.ZS
SH.PRG.ANEM SN.ITK.DEFC.ZS SH.STA.BRTW.ZS SH.STA.BFED.ZS
SH.TBS.INCD SH.TBS.DTEC.ZS SH.DYN.AIDS.ZS SH.MLR.INCD.P3 SH.DYN.NCOM.ZS SH.STA.DIAB.ZS
SH.PRV.SMOK SH.STA.SUIC.P5 SH.STA.TRAF.P5 SH.ALC.PCAP.LI SH.STA.AIRP.P5 SH.STA.WASH.P5
EN.ATM.PM25.MC.M3
SH.XPD.CHEX.GD.ZS SH.XPD.CHEX.PC.CD SH.XPD.OOPC.CH.ZS SH.XPD.GHED.GD.ZS SH.XPD.GHED.CH.ZS
SH.XPD.EHEX.CH.ZS SH.UHC.SRVS.CV.XD SH.UHC.OOPC.10.ZS
SH.MED.PHYS.ZS SH.MED.NUMW.P3 SH.MED.BEDS.ZS SH.MED.CMHW.P3
SH.H2O.BASW.ZS SH.H2O.SMDW.ZS SH.STA.BASS.ZS SH.STA.SMSS.ZS SH.STA.ODFC.ZS SH.STA.HYGN.ZS
EG.ELC.ACCS.ZS EG.CFT.ACCS.ZS
SE.ADT.LITR.ZS SE.ADT.LITR.FE.ZS SE.ADT.1524.LT.FE.ZS SE.PRM.CMPT.ZS SE.SEC.ENRR.FE SE.SEC.ENRR
SI.POV.DDAY SI.POV.NAHC SI.POV.GINI NY.GDP.PCAP.CD NY.GDP.PCAP.PP.KD SL.UEM.TOTL.ZS
SL.TLF.CACT.FE.ZS SL.AGR.EMPL.ZS SG.GEN.PARL.ZS SP.M18.2024.FE.ZS IT.CEL.SETS.P2 IT.NET.USER.ZS
""".split()

# WHO GHO indicator codes. Any code the API does not recognise is reported in the manifest.
WHO_GHO = """
WHOSIS_000001 WHOSIS_000002 WHOSIS_000015 MDG_0000000001 MDG_0000000007 MDG_0000000026
MDG_0000000020 MDG_0000000025 WHS4_100 WHS4_117 WHS4_543 WHS4_544 WHS8_110 MCV2 PCV3 ROTAC
NCDMORT3070 NCD_BMI_30A NCD_BMI_25A NCD_BMI_18A NCD_HYP_PREVALENCE_A NCD_HYP_TREATMENT_A
NCD_HYP_CONTROL_A NCD_GLUC_04 NCD_DIABETES_PREVALENCE_AGESTD NCD_PAC NCD_PAA
SA_0000001688 M_Est_smk_curr_std M_Est_tob_curr_std SDGSUICIDE MH_12 RS_198 RS_196
SDGPM25 SDGAIRBODA AIR_41 AIR_42 SDGWSHBOD WSH_SANITATION_SAFELY_MANAGED
WSH_WATER_SAFELY_MANAGED WSH_SANITATION_BASIC WSH_WATER_BASIC WSH_HYGIENE_BASIC
SDGPOISON UHC_INDEX_REPORTED FINPROTECTION_CATA_TOT_10_POP FINPROTECTION_IMP_NP_310_POP
HWF_0001 HWF_0006 HWF_0010 HWF_0014 GHED_CHEGDP_SHA2011 GHED_OOPSCHE_SHA2011
GHED_GGHE-DGGE_SHA2011 GHED_CHE_pc_US_SHA2011 MALARIA_EST_INCIDENCE MALARIA_EST_DEATHS
HIV_0000000001 HIV_0000000026 TB_e_mort_exc_tbhiv_100k TB_c_newinc TB_e_inc_num TB_1 NTD_1
MALARIA_CONF_CASES MALARIA_EST_CASES
NUTRITION_ANAEMIA_REPRODUCTIVEAGE_PREV NUTRITION_ANAEMIA_CHILDREN_PREV NUTSTUNTINGPREV
NUTOVERWEIGHTPREV NUTRITION_WH_2 NUTRITION_564 LBW_PREVALENCE SRHINSTITUTIONALBIRTH
SDGFPALL SDGIPV12M SDGIPVLT SDGODA01 SDGHEPHBSAGPRV SDGNTDTREATMENT SDGIHR2021
PRISON_F9_PREV_TOTAL CM_01 CM_02 CM_03 nmr u5mr imr WHS3_62 WHS3_41 WHS3_40 WHS3_57 WHS3_49
CHOLERA_0000000001 CHOLERA_0000000002 WHS2_138 WHS2_163 WHS2_3070_all
""".split()

# DHS indicators also harvested at subnational level (regions / provinces / zones).
DHS_SUBNATIONAL = """
CM_ECMR_C_U5M CM_ECMR_C_IMR CM_ECMR_C_NNR FE_FRTR_W_TFR FP_CUSM_W_MOD FP_CUSM_W_ANY
FP_NADM_W_UNT RH_ANCN_W_N4P RH_ANCP_W_SKP RH_DELP_C_DHF RH_DELA_C_SKP RH_PCMN_W_MOT
CH_VACC_C_BAS CH_VACC_C_NON CH_VACC_C_MSL CH_DIAR_C_DIA CH_DIAT_C_ORS CH_ARIS_C_ARI
CH_FEVR_C_FEV CN_NUTS_C_HA2 CN_NUTS_C_WH2 CN_NUTS_C_WA2 CN_ANMC_C_ANY AN_ANEM_W_ANY
AN_NUTS_W_THN CN_BRFS_C_EXB ED_LITR_W_LIT ED_LITR_M_LIT ED_EDUC_W_NED WS_SRCE_H_IMP
WS_TLET_H_IMP WS_TLET_H_NFC HC_ELEC_H_ELC HC_WIXQ_P_LOW MA_MBAY_W_B18 FE_TNPG_W_TPG
DV_SPVL_W_POS HA_CPHT_W_T1R AH_TOBC_W_ANY AH_TOBC_M_ANY
""".split()

LICENCES = {
    "worldbank": "World Bank Open Data, CC BY 4.0 (https://www.worldbank.org/en/about/legal/terms-of-use-for-datasets)",
    "who_gho": "WHO Global Health Observatory, CC BY-NC-SA 3.0 IGO unless a dataset states otherwise (https://www.who.int/about/policies/publishing/copyright)",
    "dhs": "The DHS Program indicator data via api.dhsprogram.com; attribution required (https://api.dhsprogram.com/)",
    "europepmc": "Bibliographic metadata from Europe PMC. Abstract text is stored only where the article carries a Creative Commons licence, which is recorded per record.",
}


def pmap(fn, items, workers):
    """Run fn over items on a small thread pool, keeping input order. The sources are slow, not rate-limited."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(fn, items))


def get_json(url, params=None, retries=5, timeout=120):
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8-sig"))
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 404:
                raise
        except Exception as exc:  # network errors, truncated bodies, bad JSON
            last = exc
        time.sleep(2 + attempt * 3)
    raise RuntimeError("failed after %d attempts: %s (%s)" % (retries, url, last))


def write_jsonl(path, rows):
    """Write the whole file or none of it, so a run stopped part-way never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    os.replace(str(tmp), str(path))


def read_jsonl(path):
    out = []
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


PERMANENT = ("no data returned", "all values null for this country", "no rows for this country")


def keep_previous(path, rows, missing, order):
    """A refresh must not shrink the corpus. Two kinds of series keep the copy already on disk:
    one whose request failed for a transient reason (the manifest says so), and one that is not on the
    standard list at all, because the gap search added it for a question."""
    if not path.exists():
        return rows, missing
    have = {r["code"] for r in rows}
    transient = {m["code"] for m in missing if m["reason"] not in PERMANENT}
    listed = set(order)
    kept = [old for old in read_jsonl(path)
            if old.get("code") not in have and (old.get("code") in transient or old.get("code") not in listed)]
    seen, unique = set(), []
    for old in kept:                                    # a code held twice on disk is kept once
        if old["code"] not in seen:
            seen.add(old["code"])
            unique.append(old)
    kept_codes = {k["code"]: k.get("retrieved", "earlier") for k in unique}
    for m in missing:
        if m["code"] in kept_codes:
            m["reason"] = "not refreshed this run (%s); kept the copy retrieved %s" % (m["reason"][:80], kept_codes[m["code"]])
    position = {code: i for i, code in enumerate(order)}
    return sorted(rows + unique, key=lambda r: position.get(r["code"], 10 ** 6)), missing


def not_smaller(path, rows, label, log, floor=0.8):
    """For sources fetched as one block (DHS): if the new copy has lost a fifth or more of its series, the source
    answered partially. Keep what is on disk and say so."""
    old = read_jsonl(path)
    if old and len(rows) < len(old) * floor:
        log("  %s: the source returned %d series where %d are on file; kept the copy on file" % (label, len(rows), len(old)))
        return old, True
    return rows, False


def year_span(rows):
    years = [o["year"] for r in rows for o in r.get("observations", []) if o.get("year")]
    return [min(years), max(years)] if years else None


# --------------------------------------------------------------------------- World Bank
def harvest_worldbank(iso3, start, end, today, log):
    def one(code):
        try:
            meta = get_json("https://api.worldbank.org/v2/indicator/%s" % code, {"format": "json"})
            data = get_json(
                "https://api.worldbank.org/v2/country/%s/indicator/%s" % (iso3, code),
                {"format": "json", "date": "%d:%d" % (start, end), "per_page": 200},
            )
        except Exception as exc:
            return None, {"code": code, "reason": str(exc)[:160]}
        if not isinstance(data, list) or len(data) < 2 or not data[1]:
            return None, {"code": code, "reason": "no data returned"}
        obs = sorted(
            ({"year": int(r["date"]), "value": r["value"]} for r in data[1] if r.get("value") is not None and str(r.get("date", "")).isdigit()),
            key=lambda o: o["year"],
        )
        if not obs:
            return None, {"code": code, "reason": "all values null for this country"}
        info = meta[1][0] if isinstance(meta, list) and len(meta) > 1 and meta[1] else {}
        log("  worldbank %s: %d observations" % (code, len(obs)))
        return {
            "source": "worldbank", "code": code, "country": iso3, "geo_level": "national",
            "name": info.get("name") or data[1][0]["indicator"]["value"],
            "definition": (info.get("sourceNote") or "").strip(),
            "source_org": (info.get("sourceOrganization") or "").strip(),
            "url": "https://data.worldbank.org/indicator/%s?locations=%s" % (code, data[1][0]["country"]["id"]),
            "retrieved": today, "licence": LICENCES["worldbank"], "observations": obs,
        }, None

    results = pmap(one, WORLD_BANK, 6)
    return [r for r, _ in results if r], [m for _, m in results if m]


# --------------------------------------------------------------------------- WHO GHO
def harvest_gho(iso3, start, today, log, codes=None):
    base = "https://ghoapi.azureedge.net/api/"

    def one(code):
        try:
            data = get_json(base + urllib.parse.quote(code), {"$filter": "SpatialDim eq '%s'" % iso3})
        except Exception as exc:
            return None, {"code": code, "reason": str(exc)[:160]}
        values = [v for v in data.get("value", []) if v.get("TimeDim") and int(v["TimeDim"]) >= start]
        if not values:
            return None, {"code": code, "reason": "no rows for this country"}
        try:
            meta = get_json(base + "Indicator", {"$filter": "IndicatorCode eq '%s'" % code})
            name = meta["value"][0]["IndicatorName"]
        except Exception:
            name = code
        obs = []
        for v in values:
            dims = {v[k + "Type"]: v[k] for k in ("Dim1", "Dim2", "Dim3") if v.get(k) and v.get(k + "Type")}
            obs.append({
                "year": int(v["TimeDim"]), "value": v.get("NumericValue"), "display": v.get("Value"),
                "low": v.get("Low"), "high": v.get("High"), "dims": dims,
            })
        obs.sort(key=lambda o: (o["year"], json.dumps(o["dims"], sort_keys=True)))
        log("  who_gho %s: %d observations" % (code, len(obs)))
        return {
            "source": "who_gho", "code": code, "country": iso3, "geo_level": "national", "name": name,
            "definition": "", "source_org": "World Health Organization, Global Health Observatory",
            "url": "https://www.who.int/data/gho/data/indicators/indicator-details/GHO/%s" % urllib.parse.quote(code),
            "retrieved": today, "licence": LICENCES["who_gho"], "observations": obs,
        }, None

    results = pmap(one, WHO_GHO if codes is None else codes, 4)      # an empty list means none, not the default list
    return [r for r, _ in results if r], [m for _, m in results if m]


# --------------------------------------------------------------------------- DHS
def dhs_pages(params, log, label):
    page, out = 1, []
    while True:
        q = dict(params, f="json", perpage=1000, page=page)
        data = get_json("https://api.dhsprogram.com/rest/dhs/data", q, timeout=180)
        out.extend(data.get("Data", []))
        total = data.get("TotalPages", 1)
        log("  dhs %s: page %d/%d (%d rows)" % (label, page, total, len(out)))
        if page >= total or not data.get("Data"):
            return out
        page += 1
        time.sleep(0.3)


def dhs_definitions(dhs_code, log):
    defs, page = {}, 1
    while True:
        data = get_json("https://api.dhsprogram.com/rest/dhs/indicators",
                        {"countryIds": dhs_code, "f": "json", "perpage": 1000, "page": page}, timeout=180)
        for d in data.get("Data", []):
            defs[d["IndicatorId"]] = {
                "definition": (d.get("Definition") or "").strip(),
                "topic": " / ".join(x for x in (d.get("Level1"), d.get("Level2")) if x),
                "unit": d.get("MeasurementType") or "",
                "denominator": d.get("Denominator") or "",
            }
        if page >= data.get("TotalPages", 1) or not data.get("Data"):
            break
        page += 1
    log("  dhs indicator definitions: %d" % len(defs))
    return defs


def group_dhs(records, defs, iso3, dhs_code, level, today):
    grouped = {}
    for r in records:
        grouped.setdefault(r["IndicatorId"], []).append(r)
    rows = []
    for ind_id, recs in sorted(grouped.items()):
        obs = []
        for r in recs:
            o = {"year": int(r["SurveyYear"]), "survey": r.get("SurveyId"), "value": r.get("Value")}
            if r.get("ByVariableLabel"):
                o["by"] = r["ByVariableLabel"]
            if r.get("CILow") not in ("", None):
                o["low"], o["high"] = r.get("CILow"), r.get("CIHigh")
            if level != "national":
                o["group"] = r.get("CharacteristicCategory")
                o["label"] = (r.get("CharacteristicLabel") or "").strip(". ")
            obs.append(o)
        obs.sort(key=lambda o: (o["year"], o.get("label", ""), o.get("by", "")))
        d = defs.get(ind_id, {})
        rows.append({
            "source": "dhs", "code": ind_id, "country": iso3, "geo_level": level,
            "name": recs[0].get("Indicator") or ind_id, "definition": d.get("definition", ""),
            "topic": d.get("topic", ""), "unit": d.get("unit", ""), "denominator": d.get("denominator", ""),
            "source_org": "The DHS Program (Demographic and Health Surveys)",
            "url": "https://www.statcompiler.com/en/#cc=%s&ind=%s" % (dhs_code, ind_id),
            "retrieved": today, "licence": LICENCES["dhs"], "observations": obs,
        })
    return rows


def harvest_dhs(iso3, dhs_code, today, log, all_subnational=False):
    defs = dhs_definitions(dhs_code, log)
    national = dhs_pages({"countryIds": dhs_code}, log, "national")
    nat_rows = group_dhs(national, defs, iso3, dhs_code, "national", today)
    known = {r["code"] for r in nat_rows}
    wanted = [c for c in DHS_SUBNATIONAL if c in known]
    missing = [{"code": c, "reason": "indicator id not present for this country"} for c in DHS_SUBNATIONAL if c not in known]
    sub = []
    if all_subnational:        # every indicator's regional and provincial breakdown, not only the key list
        sub = dhs_pages({"countryIds": dhs_code, "breakdown": "subnational"}, log, "subnational, all indicators")
        return nat_rows, group_dhs(sub, defs, iso3, dhs_code, "subnational", today), missing
    for i in range(0, len(wanted), 10):
        sub.extend(dhs_pages({"countryIds": dhs_code, "indicatorIds": ",".join(wanted[i:i + 10]), "breakdown": "subnational"},
                             log, "subnational %d-%d" % (i + 1, min(i + 10, len(wanted)))))
    sub_rows = group_dhs(sub, defs, iso3, dhs_code, "subnational", today)
    return nat_rows, sub_rows, missing


# --------------------------------------------------------------------------- Europe PMC
TAG = re.compile(r"<[^>]+>")


def clean(text):
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", text or ""))).strip()


def _pmc_record(r, today):
    licence = (r.get("license") or "").lower()
    abstract = clean(r.get("abstractText"))
    open_licence = licence.startswith("cc")
    return {
        "id": "%s:%s" % (r.get("source", "MED"), r.get("id")), "pmid": r.get("pmid"), "pmcid": r.get("pmcid"), "doi": r.get("doi"),
        "title": clean(r.get("title")), "authors": r.get("authorString") or "",
        "journal": ((r.get("journalInfo") or {}).get("journal") or {}).get("title") or "",
        "year": int(r.get("pubYear") or 0), "published": r.get("firstPublicationDate"),
        "pub_types": (r.get("pubTypeList") or {}).get("pubType") or [],
        "mesh": [m.get("descriptorName") for m in (r.get("meshHeadingList") or {}).get("meshHeading", []) if m.get("descriptorName")],
        "keywords": [k for k in (r.get("keywordList") or {}).get("keyword") or [] if k],
        "open_access": r.get("isOpenAccess") == "Y", "licence": licence or None,
        "abstract": abstract if (abstract and open_licence) else None,
        "abstract_withheld": bool(abstract and not open_licence),
        "cited_by": r.get("citedByCount"),
        "url": "https://europepmc.org/article/%s/%s" % (r.get("source", "MED"), r.get("id")),
        "retrieved": today,
    }


def harvest_europepmc(name, start, end, today, log):
    """One cursor-paginated query per publication year, a few years at a time. Returns ({year: [records]}, query, failed_years)."""
    template = 'TITLE:"%s" AND SRC:MED AND PUB_YEAR:%%d' % name

    def one(year):
        cursor, recs, seen = "*", [], set()
        try:
            while True:
                data = get_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                                {"query": template % year, "format": "json", "resultType": "core", "pageSize": 100, "cursorMark": cursor},
                                timeout=180)
                results = data.get("resultList", {}).get("result", [])
                for r in results:
                    rec = _pmc_record(r, today)
                    if rec["id"] not in seen and rec["title"]:
                        seen.add(rec["id"])
                        recs.append(rec)
                nxt = data.get("nextCursorMark")
                if not results or not nxt or nxt == cursor:
                    break
                cursor = nxt
            if len(recs) < int(data.get("hitCount") or 0):
                raise RuntimeError("got %d of %s records" % (len(recs), data.get("hitCount")))
        except Exception as exc:
            log("  europepmc %d: FAILED %s" % (year, str(exc)[:120]))
            return year, None
        log("  europepmc %d: %d records" % (year, len(recs)))
        return year, recs

    results = pmap(one, list(range(start, end + 1)), 5)
    by_year = {y: r for y, r in results if r}
    failed = [y for y, r in results if r is None]
    return by_year, template.replace("%d", "<year>") + " for each year %d-%d" % (start, end), failed


# --------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--iso3", default="NPL")
    ap.add_argument("--dhs", default="NP", help="DHS country code")
    ap.add_argument("--name", default="Nepal", help="country name used in the literature query")
    ap.add_argument("--start", type=int, default=1990, help="first year for indicator series")
    ap.add_argument("--lit-start", type=int, default=1995, help="first publication year for literature")
    ap.add_argument("--out", default="data/reference")
    ap.add_argument("--only", nargs="*", choices=["worldbank", "who_gho", "dhs", "europepmc"])
    ap.add_argument("--dhs-all-subnational", action="store_true", help="regional breakdowns for every DHS indicator, not only the key list")
    args = ap.parse_args(argv)

    today = dt.date.today().isoformat()
    end = dt.date.today().year
    out = Path(args.out) / args.iso3
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    todo = args.only or ["worldbank", "who_gho", "dhs", "europepmc"]

    def log(msg):
        print(msg, file=sys.stderr, flush=True)

    def record(source, entry):
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        manifest.update({"country": args.iso3, "country_name": args.name, "updated": today})
        manifest.setdefault("sources", {})[source] = entry
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")

    skipped = []

    def attempt(source, fn):
        """One source at a time: a source that is down is skipped with what is on file left as it was."""
        try:
            fn()
        except Exception as exc:
            skipped.append(source)
            log("  %s: not refreshed this run (%s). What is on file is unchanged." % (source, str(exc)[:200]))
            print("::warning::%s %s was not refreshed this run: %s" % (args.iso3, source, str(exc)[:160]))

    def worldbank():
        log("World Bank")
        rows, missing = harvest_worldbank(args.iso3, args.start, end, today, log)
        rows, missing = keep_previous(out / "indicators" / "worldbank.jsonl", rows, missing, WORLD_BANK)
        write_jsonl(out / "indicators" / "worldbank.jsonl", rows)
        record("worldbank", {"retrieved": today, "series": len(rows), "years": year_span(rows),
                             "requested_but_unavailable": missing, "licence": LICENCES["worldbank"],
                             "api": "https://api.worldbank.org/v2/"})

    def who_gho():
        log("WHO GHO")
        rows, missing = harvest_gho(args.iso3, args.start, today, log)
        rows, missing = keep_previous(out / "indicators" / "who_gho.jsonl", rows, missing, WHO_GHO)
        write_jsonl(out / "indicators" / "who_gho.jsonl", rows)
        record("who_gho", {"retrieved": today, "series": len(rows), "years": year_span(rows),
                           "requested_but_unavailable": missing, "licence": LICENCES["who_gho"],
                           "api": "https://ghoapi.azureedge.net/api/"})

    def dhs():
        log("DHS")
        nat, sub, missing = harvest_dhs(args.iso3, args.dhs, today, log, args.dhs_all_subnational)
        nat, kept_nat = not_smaller(out / "indicators" / "dhs_national.jsonl", nat, "dhs national", log)
        sub, kept_sub = not_smaller(out / "indicators" / "dhs_subnational.jsonl", sub, "dhs subnational", log)
        write_jsonl(out / "indicators" / "dhs_national.jsonl", nat)
        write_jsonl(out / "indicators" / "dhs_subnational.jsonl", sub)
        record("dhs", {"retrieved": today, "series": len(nat), "subnational_series": len(sub),
                       "years": year_span(nat), "surveys": sorted({o["survey"] for r in nat for o in r["observations"] if o.get("survey")}),
                       "requested_but_unavailable": missing, "kept_copy_on_file": kept_nat or kept_sub, "licence": LICENCES["dhs"],
                       "api": "https://api.dhsprogram.com/rest/dhs/"})

    for source, fn in (("worldbank", worldbank), ("who_gho", who_gho), ("dhs", dhs)):
        if source in todo:
            attempt(source, fn)
    if "europepmc" in todo:
        log("Europe PMC")
        by_year, query, failed = harvest_europepmc(args.name, args.lit_start, end, today, log)
        lit_dir = out / "literature"
        lit_dir.mkdir(exist_ok=True)
        for year, recs in sorted(by_year.items()):   # a year that failed keeps whatever file it already had
            write_jsonl(lit_dir / ("%d.jsonl" % year), sorted(recs, key=lambda r: r["id"]))
        every = []
        for path in sorted(lit_dir.glob("*.jsonl")):
            every.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
        years = sorted({r["year"] for r in every})
        record("europepmc", {
            "retrieved": today, "records": len(every), "query": query,
            "years": [years[0], years[-1]] if years else None,
            "years_that_failed_this_run": failed,
            "with_abstract_text": sum(1 for r in every if r["abstract"]),
            "abstract_withheld_not_openly_licensed": sum(1 for r in every if r["abstract_withheld"]),
            "licence": LICENCES["europepmc"], "api": "https://www.ebi.ac.uk/europepmc/webservices/rest/",
        })
    log("done: %s%s" % (manifest_path, (" (not refreshed: %s)" % ", ".join(skipped)) if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
