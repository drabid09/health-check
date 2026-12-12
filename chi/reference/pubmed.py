"""Harvest PubMed records for a country through NCBI E-utilities. Standard library only, no key, no daily cap.

    python -m chi.reference.pubmed --plan                 # the default plan, resuming where it stopped
    python -m chi.reference.pubmed --iso3 KEN --name Kenya --cap 50000

What is stored is the bibliographic record: title, journal, year, authors, MeSH terms, publication
types, identifiers. Abstract text is NOT stored, because PubMed does not say which abstracts may be
redistributed. Where an abstract is needed for an answer it is read from PubMed at that moment
(`abstracts()` below) and passed to the model, never written to the repository.

A country's set is every record from 1990 on that names the country in its title, abstract, MeSH
terms or author affiliation. When that is more than the cap, the public-health subset is used
(MeSH: public health, epidemiology, prevention and control, health services, health policy,
socioeconomic factors, health economics, delivery of health care) and the same number of records
is taken from every year, best match first.
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from .openalex import allocate, jsonl, write_atomic

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
TOOL = "community-health-intelligence"
PUBLIC_HEALTH = ('("public health"[MeSH Terms] OR "epidemiology"[MeSH Subheading] OR "prevention and control"[MeSH Subheading] OR '
                 '"health services"[MeSH Terms] OR "health policy"[MeSH Terms] OR "socioeconomic factors"[MeSH Terms] OR '
                 '"health care economics and organizations"[MeSH Terms] OR "delivery of health care"[MeSH Terms])')
PLAN = [("NPL", "Nepal", None), ("IND", "India", 50000), ("BGD", "Bangladesh", 50000), ("THA", "Thailand", 50000),
        ("ETH", "Ethiopia", 50000), ("GBR", "United Kingdom", 50000)]
_last = [0.0]


def call(endpoint, params, post=False):
    """One E-utilities request, at most three a second, with retries."""
    params = dict(params, tool=TOOL)
    if os.environ.get("NCBI_API_KEY"):
        params["api_key"] = os.environ["NCBI_API_KEY"]
    data = urllib.parse.urlencode(params).encode()
    last = None
    for attempt in range(6):
        wait = 0.36 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            req = urllib.request.Request(EUTILS + endpoint + ("" if post else "?" + data.decode()), data=data if post else None,
                                         headers={"User-Agent": TOOL})
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except Exception as exc:
            last = exc
            time.sleep(2 + attempt * 4)
    raise RuntimeError("PubMed request failed: %s" % last)


def term(name, year=None, public_health=False):
    t = '("%s"[Title/Abstract] OR "%s"[MeSH Terms] OR "%s"[Affiliation])' % (name, name, name)
    if public_health:
        t += " AND " + PUBLIC_HEALTH
    t += ' AND ("%s"[PDAT] : "%s"[PDAT])' % ((year, year) if year else (1990, dt.date.today().year))
    return t


def count(query):
    return int(json.loads(call("esearch.fcgi", {"db": "pubmed", "retmode": "json", "retmax": 0, "term": query}))["esearchresult"]["count"])


def ids(query, n, start=0):
    n = max(0, min(n, 9999 - start))               # the service serves at most the first 9,999 results of a query
    if not n:
        return []
    out = json.loads(call("esearch.fcgi", {"db": "pubmed", "retmode": "json", "retstart": start, "retmax": n, "sort": "relevance", "term": query}))
    return out["esearchresult"].get("idlist", [])


def distinct_pmids(folder):
    seen = set()
    for path in folder.glob("*.jsonl"):
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    try:
                        seen.add(json.loads(line)["pmid"])
                    except (ValueError, KeyError, TypeError):
                        pass                                  # a line cut short by a stopped run
    return seen


def top_up(iso3, name, cap, folder, state, today, log):
    """A record dated in two years is returned for both, so the year files overlap a little. Fetch further
    records, year by year, until the country holds `cap` distinct records or the source has no more."""
    seen = distinct_pmids(folder)
    for _round in range(4):
        short = cap - len(seen)
        if short <= 0:
            break
        per_year = -(-short * 12 // (10 * len(state["plan"]))) + 5            # the shortfall spread over the years, plus a margin
        added = 0
        for year in sorted(state["plan"], reverse=True):
            if len(seen) >= cap:
                break
            taken = state.setdefault("requested", {}).get(year, state["plan"][year])
            more = ids(term(name, int(year), state["public_health_subset"]), per_year, taken)
            state["requested"][year] = taken + len(more)
            fresh = [i for i in more if i not in seen][:cap - len(seen)]
            rows = []
            for i in range(0, len(fresh), 200):
                for rec, _abstract in parse(fetch(fresh[i:i + 200])):
                    if rec["title"] and rec["pmid"] not in seen:
                        rec.update({"year": int(year), "country": iso3, "retrieved": today})
                        rows.append(rec)
                        seen.add(rec["pmid"])
            if rows:
                with (folder / ("%s.jsonl" % year)).open("a", encoding="utf-8") as fh:
                    fh.write(jsonl(rows))                 # one write, so a stopped run cannot leave half a record
                state["years"][year] = state["years"].get(year, 0) + len(rows)
                added += len(rows)
            write_atomic(folder / "_state.json", json.dumps(state, sort_keys=True))
        log("  %s: topped up by %d to %d distinct records" % (iso3, added, len(seen)))
        if not added:
            break
    return len(seen)


def _text(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def parse(xml_bytes):
    """Yield (record, abstract_text) for each article in an efetch response."""
    root = ET.fromstring(xml_bytes)
    for art in root.iter("PubmedArticle"):
        cit = art.find("MedlineCitation")
        article = cit.find("Article") if cit is not None else None
        if article is None:
            continue
        pmid = _text(cit.find("PMID"))
        authors = []
        for a in article.findall("AuthorList/Author")[:3]:
            name = " ".join(x for x in (_text(a.find("LastName")), _text(a.find("Initials"))) if x) or _text(a.find("CollectiveName"))
            if name:
                authors.append(name)
        if len(article.findall("AuthorList/Author")) > 3:
            authors.append("et al.")
        idmap = {i.get("IdType"): (i.text or "").strip() for i in art.findall("PubmedData/ArticleIdList/ArticleId")}
        abstract = " ".join(_text(t) for t in article.findall("Abstract/AbstractText"))
        pubdate = article.find("Journal/JournalIssue/PubDate")
        year_text = (_text(pubdate.find("Year")) or _text(pubdate.find("MedlineDate"))[:4]) if pubdate is not None else ""
        yield {
            "year": int(year_text) if year_text.isdigit() else 0,
            "id": "PM:" + pmid, "pmid": pmid, "doi": idmap.get("doi") or None, "pmcid": idmap.get("pmc") or None,
            "title": _text(article.find("ArticleTitle")), "authors": ", ".join(authors),
            "journal": _text(article.find("Journal/Title")), "language": _text(article.find("Language")),
            "pub_types": [_text(p) for p in article.findall("PublicationTypeList/PublicationType")][:5],
            "mesh": [_text(m.find("DescriptorName")) for m in cit.findall("MeshHeadingList/MeshHeading")][:25],
            "keywords": [_text(k) for k in cit.findall("KeywordList/Keyword")][:10],
            "abstract": None, "abstract_withheld": bool(abstract),
            "url": "https://pubmed.ncbi.nlm.nih.gov/%s/" % pmid,
        }, abstract


def fetch(pmids):
    return call("efetch.fcgi", {"db": "pubmed", "retmode": "xml", "id": ",".join(pmids)}, post=True)


def abstracts(pmids):
    """Read abstracts from PubMed now, for use in an answer. Returns {pmid: text}. Never raises."""
    pmids = [str(p) for p in pmids if p][:40]
    if not pmids or os.environ.get("CHI_LIVE_ABSTRACTS", "1") == "0":
        return {}
    try:
        return {rec["pmid"]: text for rec, text in parse(fetch(pmids)) if text}
    except Exception:
        return {}


def harvest_country(iso3, name, cap, out_root, log):
    today = dt.date.today().isoformat()
    this_year = dt.date.today().year
    folder = Path(out_root) / iso3 / "literature_pubmed"
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"plan": None, "years": {}, "done": False}
    if not state["done"]:
        if state["plan"] is None:
            total = count(term(name))
            subset = cap is not None and count(term(name, public_health=True)) >= cap
            counts = {y: count(term(name, y, subset)) for y in range(1990, this_year + 1)}
            state.update({"available": total, "public_health_subset": subset, "plan": {str(y): n for y, n in allocate(counts, cap, 9999).items()}})
            write_atomic(state_path, json.dumps(state, sort_keys=True))
            log("  %s: %d at source; taking %d%s" % (iso3, total, sum(state["plan"].values()), " from the public-health subset" if subset else ""))
        for year in sorted(state["plan"], reverse=True):
            if year in state["years"]:
                continue
            want = state["plan"][year]
            wanted = ids(term(name, int(year), state["public_health_subset"]), want)[:want]
            rows = []
            for i in range(0, len(wanted), 200):
                for rec, _abstract in parse(fetch(wanted[i:i + 200])):
                    if rec["title"]:
                        rec.update({"year": int(year), "country": iso3, "retrieved": today})
                        rows.append(rec)
            write_atomic(folder / ("%s.jsonl" % year), jsonl(rows))
            state["years"][year] = len(rows)
            write_atomic(state_path, json.dumps(state, sort_keys=True))
            log("  %s %s: %d (total %d)" % (iso3, year, len(rows), sum(state["years"].values())))
        state["done"] = True
        write_atomic(state_path, json.dumps(state, sort_keys=True))
    distinct = top_up(iso3, name, cap, folder, state, today, log) if cap else len(distinct_pmids(folder))
    path = Path(out_root) / iso3 / "manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {}
    manifest.setdefault("country", iso3)
    manifest.setdefault("country_name", name)
    manifest["updated"] = today
    years = sorted(int(y) for y in state["years"])
    manifest.setdefault("sources", {})["pubmed"] = {
        "retrieved": today, "records": distinct, "lines_on_file": sum(state["years"].values()), "available_at_source": state.get("available"),
        "public_health_subset": state.get("public_health_subset"), "cap": cap, "complete": state["done"],
        "years": [years[0], years[-1]] if years else None,
        "query": term(name, public_health=bool(state.get("public_health_subset"))),
        "selection": "Every matching record." if not state.get("public_health_subset") and sum(state["years"].values()) >= (state.get("available") or 0) * 0.98 else
                     "The same number of records from each publication year, best match first, up to the cap.",
        "licence": "Bibliographic records from PubMed (NLM). Abstract text is not stored; it is read from PubMed when needed.",
        "api": EUTILS,
    }
    write_atomic(path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return distinct


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--iso3")
    ap.add_argument("--name")
    ap.add_argument("--cap", type=int, default=50000)
    ap.add_argument("--out", default="data/reference")
    ap.add_argument("--only", nargs="*")
    args = ap.parse_args(argv)

    def log(msg):
        print(msg, file=sys.stderr, flush=True)

    if args.plan:
        plan = [p for p in PLAN if not args.only or p[0] in args.only]
    elif args.iso3 and args.name:
        plan = [(args.iso3, args.name, args.cap or None)]
    else:
        ap.error("give --plan, or --iso3 and --name")
    for iso3, name, cap in plan:
        log("%s (%s)" % (name, iso3))
        n = harvest_country(iso3, name, cap, args.out, log)
        log("  %s: %d records" % (iso3, n))
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
