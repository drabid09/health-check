"""Harvest research literature at scale from OpenAlex (open catalogue, CC0 metadata). Standard library only.

    python -m chi.reference.openalex --plan            # work through the default plan, resuming where it stopped
    python -m chi.reference.openalex --iso3 KEN --name Kenya --health 50000

A "set" is one slice of the catalogue for one country: works since 1990 whose title or abstract
mentions the country, in one research domain. When a set is capped, the same number of works is
taken from every publication year (most cited first within the year), so the sample is spread
across the whole period rather than skewed to the oldest, most-cited papers.

  health   Health Sciences
  social   Social Sciences (the sociocultural, economic and governance context)

The service allows a limited number of requests per day without an account. The harvest is
resumable: progress is saved after every page, a daily limit ends the run cleanly, and the next
run (by hand or by the scheduled workflow) continues from the same point.

Abstract text is stored only where the work carries a Creative Commons or public-domain licence.
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://api.openalex.org/works"
USER_AGENT = "community-health-intelligence-harvester/0.2 (public health reference corpus)"
DOMAINS = {"health": "4", "social": "2"}
SELECT = ("id,doi,title,publication_year,publication_date,type,language,cited_by_count,primary_topic,open_access,"
          "best_oa_location,primary_location,ids,keywords,abstract_inverted_index")

# Country, name as searched, and the cap for each set (None = everything available).
PLAN = [
    ("NPL", "Nepal", {"health": None, "social": 20000}),
    ("IND", "India", {"health": 50000}),
    ("BGD", "Bangladesh", {"health": 50000}),
    ("THA", "Thailand", {"health": 50000}),
    ("ETH", "Ethiopia", {"health": 50000}),
    ("GBR", "United Kingdom", {"health": 50000}),
]


class DailyLimit(Exception):
    pass


def write_atomic(path, text):
    """Write the whole file or none of it, so a run stopped part-way never leaves half a file behind."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(str(tmp), str(path))


def jsonl(rows):
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def fetch(params):
    if os.environ.get("OPENALEX_API_KEY"):
        params = dict(params, api_key=os.environ["OPENALEX_API_KEY"])
    url = API + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    last = None
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 403):
                body = exc.read().decode("utf-8", "replace")[:300]
                if attempt >= 1 or "day" in body.lower() or "credit" in body.lower() or "limit" in body.lower():
                    raise DailyLimit(body or str(exc))
        except Exception as exc:
            last = exc
        time.sleep(3 + attempt * 4)
    raise RuntimeError("OpenAlex request failed: %s" % last)


def abstract_text(inverted):
    if not inverted:
        return ""
    words = {}
    for word, positions in inverted.items():
        for p in positions:
            words[p] = word
    return " ".join(words[i] for i in sorted(words))


def record(work, iso3, set_name, today):
    loc = work.get("best_oa_location") or {}
    licence = (loc.get("license") or "").lower()
    open_licence = licence.startswith("cc") or licence == "public-domain"
    abstract = abstract_text(work.get("abstract_inverted_index"))
    topic = work.get("primary_topic") or {}
    ids = work.get("ids") or {}
    wid = (work.get("id") or "").rsplit("/", 1)[-1]
    doi = (work.get("doi") or "").replace("https://doi.org/", "")
    pmid = (ids.get("pmid") or "").rsplit("/", 1)[-1] or None
    source = ((work.get("primary_location") or {}).get("source") or {}).get("display_name") or ""
    return {
        "id": "OA:" + wid, "doi": doi or None, "pmid": pmid, "title": " ".join((work.get("title") or "").split()),
        "year": work.get("publication_year") or 0, "published": work.get("publication_date"), "type": work.get("type"),
        "language": work.get("language"), "journal": source, "cited_by": work.get("cited_by_count") or 0,
        "topic": topic.get("display_name") or "", "subfield": (topic.get("subfield") or {}).get("display_name") or "",
        "field": (topic.get("field") or {}).get("display_name") or "",
        "keywords": [k.get("display_name") for k in (work.get("keywords") or []) if k.get("display_name")][:8],
        "open_access": bool((work.get("open_access") or {}).get("is_oa")), "licence": licence or None,
        "abstract": abstract if (abstract and open_licence) else None, "abstract_withheld": bool(abstract and not open_licence),
        "url": ("https://doi.org/" + doi) if doi else (loc.get("landing_page_url") or work.get("id") or ""),
        "country": iso3, "set": set_name, "retrieved": today,
    }


def allocate(counts, cap, per_query_limit=10000):
    """How many works to take from each year so the total is the cap: the same number from every year,
    except years that have fewer. Without a key the service returns at most 10,000 results per query."""
    counts = {y: min(c, per_query_limit) for y, c in counts.items() if c}
    if cap is None or sum(counts.values()) <= cap:
        return counts
    lo, hi = 0, max(counts.values())
    while lo < hi:                                   # largest level whose total stays within the cap
        mid = (lo + hi + 1) // 2
        if sum(min(c, mid) for c in counts.values()) <= cap:
            lo = mid
        else:
            hi = mid - 1
    return {y: min(c, lo) for y, c in counts.items()}


def harvest_country(iso3, name, caps, out_root, log, max_requests=None):
    """Year-by-year harvest. Returns (requests_used, complete). Raises DailyLimit with progress saved."""
    today = dt.date.today().isoformat()
    this_year = dt.date.today().year
    folder = Path(out_root) / iso3 / "literature_openalex"
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"sets": {}}
    used = 0

    def save():
        write_atomic(state_path, json.dumps(state, sort_keys=True))

    try:
        for set_name, cap in caps.items():
            base = 'title_and_abstract.search:"%s",primary_topic.domain.id:%s' % (name, DOMAINS[set_name])
            st = state["sets"].setdefault(set_name, {"years": {}, "plan": None, "available": None, "count": 0, "done": False})
            st["query"] = "%s, 1990-%d, year by year, most cited first within each year" % (base, this_year)
            if st["done"]:
                continue
            if st["plan"] is None:
                if max_requests is not None and used >= max_requests:
                    return used, False
                grouped = fetch({"filter": base + ",publication_year:1990-%d" % this_year, "group_by": "publication_year"})
                used += 1
                counts = {int(g["key"]): g["count"] for g in grouped.get("group_by", []) if str(g.get("key", "")).isdigit()}
                st["available"] = sum(counts.values())
                st["plan"] = {str(y): n for y, n in allocate(counts, cap).items()}
                save()
            for year in sorted(st["plan"], reverse=True):
                if year in st["years"]:
                    continue
                want, rows, page = st["plan"][year], [], 1
                while len(rows) < want:
                    if max_requests is not None and used >= max_requests:
                        return used, False
                    data = fetch({"filter": "%s,publication_year:%s" % (base, year), "sort": "cited_by_count:desc", "per-page": 200,
                                  "page": page, "select": SELECT})
                    used += 1
                    results = data.get("results") or []
                    rows.extend(record(w, iso3, set_name, today) for w in results if w.get("title"))
                    if len(results) < 200:
                        break
                    page += 1
                rows = rows[:want]
                write_atomic(folder / ("%s-%s.jsonl" % (set_name, year)), jsonl(rows))
                st["years"][year] = len(rows)
                st["count"] = sum(st["years"].values())
                save()
                log("  %s %s %s: %d (total %d of %s)" % (iso3, set_name, year, len(rows), st["count"], cap or st["available"]))
            st["done"] = True
            save()
        return used, True
    finally:
        save()
        _manifest(Path(out_root) / iso3, iso3, name, state, today)


def _manifest(country_dir, iso3, name, state, today):
    path = country_dir / "manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {}
    manifest.setdefault("country", iso3)
    manifest.setdefault("country_name", name)
    manifest["updated"] = today
    sets = {k: {"records": v["count"], "available_at_source": v["available"], "complete": v["done"], "query": v.get("query", ""),
                "years": [min(map(int, v["years"])), max(map(int, v["years"]))] if v["years"] else None}
            for k, v in state["sets"].items()}
    manifest.setdefault("sources", {})["openalex"] = {
        "retrieved": today, "records": sum(v["count"] for v in state["sets"].values()), "sets": sets,
        "complete": bool(state["sets"]) and all(v["done"] for v in state["sets"].values()),
        "licence": "OpenAlex metadata is CC0. Abstract text is stored only where the work has a Creative Commons or public-domain licence, recorded per record.",
        "api": "https://api.openalex.org/",
    }
    write_atomic(path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plan", action="store_true", help="work through the default plan")
    ap.add_argument("--iso3")
    ap.add_argument("--name")
    ap.add_argument("--health", type=int, default=50000)
    ap.add_argument("--social", type=int, default=0)
    ap.add_argument("--out", default="data/reference")
    ap.add_argument("--max-requests", type=int, default=None, help="stop after this many requests (progress is kept)")
    ap.add_argument("--only", nargs="*", help="with --plan: only these ISO3 codes")
    args = ap.parse_args(argv)

    def log(msg):
        print(msg, file=sys.stderr, flush=True)

    if args.plan:
        plan = [p for p in PLAN if not args.only or p[0] in args.only]
    elif args.iso3 and args.name:
        caps = {"health": args.health}
        if args.social:
            caps["social"] = args.social
        plan = [(args.iso3, args.name, caps)]
    else:
        ap.error("give --plan, or --iso3 and --name")
    budget = args.max_requests
    for iso3, name, caps in plan:
        log("%s (%s)" % (name, iso3))
        try:
            used, complete = harvest_country(iso3, name, caps, args.out, log, budget)
        except DailyLimit as exc:
            log("Stopped: the source's daily request limit was reached (%s). Progress is saved; run again tomorrow to continue." % str(exc)[:120])
            return 0
        log("  %s: %s after %d requests" % (iso3, "complete" if complete else "paused", used))
        if budget is not None:
            budget -= used
            if budget <= 0:
                log("Stopped: request budget for this run used. Progress is saved.")
                return 0
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
