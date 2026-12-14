"""Harvest what each government reports about its own immunisation programme, next to the international estimate.

    python -m chi.reference.wiise --plan                 # every country in the corpus
    python -m chi.reference.wiise --iso3 NPL

Source: the WHO Immunization Data portal (its public data service, WIISE). For each vaccine and year it holds
three figures, kept here as three separate series so they can be compared:

  ADMIN     administrative coverage: doses recorded by the health system divided by the government's target
            population, reported by the government on the WHO/UNICEF Joint Reporting Form
  OFFICIAL  the figure the government considers its best estimate, reported on the same form
  WUENIC    the WHO/UNICEF estimate, made by reviewing the government's reports together with surveys

It also records the year each vaccine entered the national schedule, which the policy lens uses.
Standard library only. A source that does not answer leaves what is on file untouched.
"""
import argparse
import datetime as dt
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .openalex import write_atomic

API = "https://xmart-api-public.who.int/WIISE/"
USER_AGENT = "community-health-intelligence-harvester/0.2 (public health reference corpus)"
LICENCE = ("WHO Immunization Data portal, CC BY-NC-SA 3.0 IGO unless a dataset states otherwise "
           "(https://www.who.int/about/policies/publishing/copyright)")
PORTAL = "https://immunizationdata.who.int/"
PLAN = ["NPL", "IND", "BGD", "THA", "ETH", "GBR"]
# The routine childhood schedule: the vaccines whose coverage is tracked year after year.
ANTIGENS = ["BCG", "DTPCV1", "DTPCV3", "HEPB_BD", "HEPB3", "HIB3", "IPV1", "IPV2", "MCV1", "MCV2", "PCVC", "POL3", "RCV1", "ROTAC", "YFV"]
CATEGORIES = {
    "ADMIN": ("government", "administrative coverage reported by the government",
              "Doses recorded by the health system divided by the government's own target population, as the government reported it "
              "on the WHO/UNICEF Joint Reporting Form. It can pass 100% when the target population is under-counted."),
    "OFFICIAL": ("government", "the government's official estimate",
                 "The coverage figure the government considers most accurate, as it reported on the WHO/UNICEF Joint Reporting Form. "
                 "It may rest on administrative records, a survey, or both."),
    "WUENIC": ("international", "WHO/UNICEF estimate",
               "The WHO and UNICEF estimate of national immunisation coverage, made by reviewing the government's reports together "
               "with household surveys."),
}


def get(view, params, retries=5):
    url = API + view + "?" + urllib.parse.urlencode(dict(params, **{"$format": "json"}), quote_via=urllib.parse.quote)
    rows, last = [], None
    while url:
        for attempt in range(retries):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as resp:
                    page = json.loads(resp.read().decode("utf-8-sig"))
                break
            except Exception as exc:
                last = exc
                time.sleep(2 + attempt * 4)
        else:
            raise RuntimeError("WHO immunisation data did not answer: %s" % last)
        rows.extend(page.get("value", []))
        url = page.get("@odata.nextLink")
    return rows


def coverage_series(iso3, rows, today):
    """Rows of the coverage table -> one series per vaccine and category."""
    grouped = {}
    for r in rows:
        if r.get("ANTIGEN") in ANTIGENS and r.get("COVERAGE_CATEGORY") in CATEGORIES and isinstance(r.get("COVERAGE"), (int, float)):
            grouped.setdefault((r["ANTIGEN"], r["COVERAGE_CATEGORY"]), []).append(r)
    out = []
    for (antigen, category), recs in sorted(grouped.items(), key=lambda kv: (ANTIGENS.index(kv[0][0]), list(CATEGORIES).index(kv[0][1]))):
        owner, label, definition = CATEGORIES[category]
        obs = []
        for r in sorted(recs, key=lambda r: r["YEAR"]):
            o = {"year": int(r["YEAR"]), "value": round(float(r["COVERAGE"]), 1)}
            if isinstance(r.get("DOSES"), (int, float)) and isinstance(r.get("TARGET_NUMBER"), (int, float)):
                o["doses"], o["target"] = int(r["DOSES"]), int(r["TARGET_NUMBER"])
            obs.append(o)
        out.append({
            "source": "who_immunization", "code": "%s.%s" % (antigen, category), "country": iso3, "geo_level": "national",
            "name": "%s coverage (%%): %s" % (recs[0].get("ANTIGEN_DESCRIPTION") or antigen, label),
            "definition": definition, "topic": "Immunization / coverage by who reported it", "owner": owner, "antigen": antigen, "category": category,
            "source_org": "WHO Immunization Data portal (WHO/UNICEF Joint Reporting Form; WUENIC)",
            "url": PORTAL, "retrieved": today, "licence": LICENCE, "observations": obs,
        })
    return out


def introductions(iso3, rows, today):
    """Year each vaccine entered the national schedule, as the government reported it."""
    out = []
    for r in rows:
        year = str(r.get("YEAR_INTRO_NATIONAL") or "").strip()
        if year.isdigit() and 1900 < int(year) <= dt.date.today().year:
            out.append({"antigen": r.get("ANTIGEN"), "name": r.get("ANTIGEN_NAME") or r.get("ANTIGEN"), "year": int(year)})
    return {"country": iso3, "retrieved": today, "source": "WHO Immunization Data portal: year of introduction into the national schedule",
            "url": PORTAL, "licence": LICENCE, "introductions": sorted(out, key=lambda x: (x["year"], x["antigen"] or ""))}


def harvest_country(iso3, out_root, log):
    today = dt.date.today().isoformat()
    folder = Path(out_root) / iso3
    cover = coverage_series(iso3, get("MT_AD_COV_LONG", {"$filter": "CODE eq '%s'" % iso3,
                                                          "$select": "YEAR,ANTIGEN,ANTIGEN_DESCRIPTION,COVERAGE_CATEGORY,TARGET_NUMBER,DOSES,COVERAGE"}), today)
    if not cover:
        raise RuntimeError("the source returned no coverage rows for %s" % iso3)
    (folder / "indicators").mkdir(parents=True, exist_ok=True)
    write_atomic(folder / "indicators" / "who_immunization.jsonl", "".join(json.dumps(s, ensure_ascii=False, sort_keys=True) + "\n" for s in cover))
    try:
        intro = introductions(iso3, get("V_RI_INTRO_YEAR_LONG", {"$filter": "COUNTRY eq '%s'" % iso3,
                                                                  "$select": "COUNTRY,ANTIGEN,ANTIGEN_NAME,YEAR_INTRO_NATIONAL"}), today)
        if intro["introductions"]:
            write_atomic(folder / "vaccine_introductions.json", json.dumps(intro, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    except Exception as exc:                  # the coverage series are the main thing; this table is kept from the last run
        log("  %s: vaccine introduction years not refreshed (%s)" % (iso3, str(exc)[:120]))
    years = [o["year"] for s in cover for o in s["observations"]]
    path = folder / "manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {"country": iso3}
    manifest.setdefault("sources", {})["who_immunization"] = {
        "retrieved": today, "series": len(cover), "years": [min(years), max(years)],
        "government_reported_series": sum(1 for s in cover if s["owner"] == "government"),
        "licence": LICENCE, "api": API}
    manifest["updated"] = today
    write_atomic(path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return len(cover)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--iso3")
    ap.add_argument("--out", default="data/reference")
    args = ap.parse_args(argv)

    def log(msg):
        print(msg, file=sys.stderr, flush=True)

    if not (args.plan or args.iso3):
        ap.error("give --plan or --iso3")
    for iso3 in (PLAN if args.plan else [args.iso3]):
        try:
            log("%s: %d series" % (iso3, harvest_country(iso3, args.out, log)))
        except Exception as exc:
            log("%s: not refreshed this run (%s). What is on file is unchanged." % (iso3, str(exc)[:200]))
            print("::warning::%s immunisation coverage was not refreshed this run: %s" % (iso3, str(exc)[:160]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
