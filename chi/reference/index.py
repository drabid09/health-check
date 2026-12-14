"""Retrieval index over the reference corpus (the R in RAG).

The corpus in data/reference/ is the source of truth and is version-controlled.
This module derives a SQLite FTS5 index from it (BM25 ranking, Porter stemming).
The index is a build artefact: delete it and it is rebuilt from the JSONL files.

Retrieval is lexical, not embedding-based. That is a deliberate first-version
choice: it needs no model download or external service, its ranking is
inspectable, and it works offline. docs/ARCHITECTURE.md covers the trade-off.
"""
import json
import re
import sqlite3
import threading
from pathlib import Path

from ..config import settings

STOPWORDS = set("""
a about above after again all also am an and any are as at be because been before being below between both but by can
could did do does doing down during each few for from further had has have having he her here hers him his how i if in
into is it its just me more most my no nor not now of off on once only or other our out over own same she should so some
such than that the their them then there these they this those through to too under until up very was we were what when
where which while who whom why will with would you your among per via within without high low rate rates level levels
problem problems issue issues reported report concern concerns people population community communities area local
health nepal nepali nepalese study studies among based using
""".split())

SOURCE_LABELS = {
    "worldbank": "World Bank Open Data",
    "who_gho": "WHO Global Health Observatory",
    "dhs": "The DHS Program",
    "who_immunization": "WHO Immunization Data",
    "europepmc": "Europe PMC (MEDLINE)",
    "openalex": "OpenAlex",
    "pubmed": "PubMed",
}

# Lexical retrieval cannot see that two spellings are one word, so queries are expanded with the other
# spelling (sources mix British and American English) and with a few standard public-health equivalents.
SPELLING = [("isation", "ization"), ("ising", "izing"), ("ised", "ized"), ("aemi", "emi"), ("paed", "ped"),
            ("haem", "hem"), ("rrhoea", "rrhea"), ("oedema", "edema"), ("foet", "fet"), ("gynaec", "gynec"),
            ("programme", "program")]
EQUIVALENTS = {
    "antenatal": ["prenatal"], "prenatal": ["antenatal"], "anc": ["antenatal", "prenatal"],
    "immunisation": ["vaccination"], "immunization": ["vaccination"], "vaccination": ["immunization", "immunisation"],
    "tb": ["tuberculosis"], "tuberculosis": ["tb"], "childbirth": ["delivery"], "malnutrition": ["undernutrition"],
    "undernutrition": ["malnutrition"], "labour": ["labor"], "labor": ["labour"], "behaviour": ["behavior"],
    "behavior": ["behaviour"], "diarrhoeal": ["diarrheal", "diarrhoea", "diarrhea"], "diarrheal": ["diarrhoeal", "diarrhoea", "diarrhea"],
}


def expand(terms):
    out = list(terms)
    for t in terms:
        for a, b in SPELLING:
            if a in t:
                out.append(t.replace(a, b))
            elif b in t:
                out.append(t.replace(b, a))
        out.extend(EQUIVALENTS.get(t, []))
    seen = set()
    return [t for t in out if not (t in seen or seen.add(t))]


_lock = threading.Lock()


def tokenize(text, limit=28):
    seen, out = set(), []
    for tok in re.findall(r"[a-zA-Z][a-zA-Z\-]{2,}", (text or "").lower()):
        tok = tok.strip("-")
        if tok in STOPWORDS or tok in seen or len(tok) < 3:
            continue
        seen.add(tok)
        out.append(tok)
        if len(out) >= limit:
            break
    return out


def _fmt(v):
    if v is None:
        return "n/a"
    if isinstance(v, (int, float)):
        return ("%.2f" % v).rstrip("0").rstrip(".") if abs(v) < 1000 else "{:,.0f}".format(v)
    return str(v)


def plain_series(ind):
    """Return ([(year, value)], note) when the indicator has one unambiguous national series, else (None, reason)."""
    obs = [o for o in ind.get("observations", []) if isinstance(o.get("value"), (int, float))]
    note = ""
    if ind.get("geo_level") != "national":
        return None, "subnational breakdown"
    if ind["source"] == "who_gho":
        totals = ("SEX_BTSX", "RESIDENCEAREATYPE_TOTL", "TOTAL")
        plain = [o for o in obs if not o.get("dims") or all(v in totals for v in o["dims"].values())]
        if not plain:
            return None, "only disaggregated values (by sex, age or residence) are published"
        obs = plain
    elif ind["source"] == "dhs":
        groups = {}
        for o in obs:
            groups.setdefault(o.get("by", ""), []).append(o)
        if groups:
            by, obs = max(groups.items(), key=lambda kv: len({o["year"] for o in kv[1]}))
            note = by
    by_year = {}
    for o in obs:
        by_year.setdefault(o["year"], []).append(o["value"])
    if any(len(v) > 1 for v in by_year.values()):
        return None, "more than one value per year"
    pts = sorted((y, v[0]) for y, v in by_year.items())
    return (pts, note) if pts else (None, "no numeric values")


def describe_trend(points):
    """Plain description of first-to-last change. Descriptive only: no significance or causal claim."""
    if not points or len(points) < 2:
        return None
    (y0, v0), (y1, v1) = points[0], points[-1]
    if v0 == 0:
        direction = "stable" if v1 == 0 else "increasing"
    else:
        change = (v1 - v0) / abs(v0)
        direction = "stable" if abs(change) < 0.05 else ("increasing" if change > 0 else "decreasing")
    return {"first_year": y0, "first_value": v0, "last_year": y1, "last_value": v1, "direction": direction,
            "points": len(points)}


def _indicator_doc(ind):
    # Some sources publish projections beyond the retrieval date. They are not observations, so they are left out.
    cutoff = int(str(ind.get("retrieved") or "9999")[:4])
    projected = sorted({o["year"] for o in ind.get("observations", []) if o.get("year") and o["year"] > cutoff})
    ind = dict(ind, observations=[o for o in ind.get("observations", []) if not o.get("year") or o["year"] <= cutoff])
    if projected:
        ind["projections_omitted"] = "%d–%d" % (projected[0], projected[-1])
    obs = ind.get("observations", [])
    years = [o["year"] for o in obs if o.get("year")]
    parts = [ind.get("definition", ""), ind.get("topic", "")]
    pts, note = plain_series(ind)
    if pts:
        parts.append("Series%s: %s" % (" (%s)" % note if note else "", "; ".join("%d: %s" % (y, _fmt(v)) for y, v in pts)))
    else:
        lines = []
        for o in obs[-120:]:
            label = o.get("label") or ", ".join((o.get("dims") or {}).values()) or o.get("by", "")
            lines.append("%s %s: %s" % (o["year"], label, _fmt(o.get("value") if o.get("value") is not None else o.get("display"))))
        parts.append("Values: " + "; ".join(lines))
    level = ind.get("geo_level", "national")
    key = "%s:%s" % (ind["source"], ind["code"]) + ("" if level == "national" else ":" + level)
    title = ind["name"] + ("" if level == "national" else " (by region / province)")
    return {
        "key": key, "kind": "indicator", "source": ind["source"], "title": title,
        "body": " ".join(p for p in parts if p)[:8000],
        "year_start": min(years) if years else None, "year_end": max(years) if years else None,
        "geo_level": level, "url": ind.get("url", ""), "licence": ind.get("licence", ""),
        "meta": {k: ind.get(k) for k in ("code", "definition", "source_org", "retrieved", "topic", "unit", "denominator", "observations", "projections_omitted")},
    }


def _literature_doc(rec):
    mesh = [m for m in rec.get("mesh") or [] if m]            # sources occasionally return null entries
    keywords = [k for k in rec.get("keywords") or [] if k]
    topic = "; ".join(x for x in (rec.get("topic"), rec.get("subfield")) if x)
    body = " ".join(filter(None, [
        rec.get("abstract") or "",
        "MeSH: " + "; ".join(mesh) if mesh else "",
        "Topic: " + topic if topic else "",
        "Keywords: " + "; ".join(keywords) if keywords else "",
    ]))
    rid = str(rec.get("id", ""))
    source = "openalex" if rid.startswith("OA:") else ("pubmed" if rid.startswith("PM:") else "europepmc")
    return {
        "key": rec["id"], "kind": "literature", "source": source, "title": rec["title"], "body": body,
        "year_start": rec.get("year"), "year_end": rec.get("year"), "geo_level": "national",
        "url": rec.get("url", ""), "licence": rec.get("licence") or "",
        "meta": {k: rec.get(k) for k in ("pmid", "pmcid", "doi", "authors", "journal", "pub_types", "open_access",
                                         "abstract_withheld", "cited_by", "retrieved", "published", "set", "field")},
    }


def country_dirs(reference_dir=None, primary=None):
    """Country folders in the corpus, the primary country first."""
    root = Path(reference_dir or settings.reference_dir)
    primary = primary or settings.country
    dirs = sorted((d for d in root.iterdir() if d.is_dir() and (d / "manifest.json").exists()), key=lambda d: (d.name != primary, d.name)) if root.exists() else []
    return dirs


def country_names(reference_dir=None):
    out = {}
    for d in country_dirs(reference_dir):
        try:
            out[d.name] = json.loads((d / "manifest.json").read_text()).get("country_name") or d.name
        except ValueError:
            out[d.name] = d.name
    return out


def _lines(path):
    """Records in a JSON-lines file. A line that cannot be read (a write cut short) is skipped, not fatal:
    the harvest that owns the file rewrites it on its next run."""
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict):
                    yield rec


def iter_corpus(country_dir, primary=True, seen=None):
    """Documents for one country. `seen` carries DOIs and PMIDs already yielded for this country, so a paper
    held by two sources is indexed once. (A paper that concerns two countries is listed under both.)"""
    seen = seen if seen is not None else set()
    iso3 = country_dir.name
    ind_dir = country_dir / "indicators"
    for path in sorted(ind_dir.glob("*.jsonl")) if ind_dir.exists() else []:
        for ind in _lines(path):
            doc = _indicator_doc(ind)
            if not primary:
                doc["key"] += "@" + iso3
            doc["country"] = iso3
            yield doc
    # Richest record first: Europe PMC and OpenAlex may hold the abstract; PubMed records are metadata only.
    for sub in ("literature", "literature_openalex", "literature_pubmed"):
        lit_dir = country_dir / sub
        for path in sorted(lit_dir.glob("*.jsonl")) if lit_dir.exists() else []:
            for rec in _lines(path):
                ids = [("doi:" + rec["doi"].lower()) if rec.get("doi") else None, ("pmid:" + str(rec["pmid"])) if rec.get("pmid") else None]
                if any(i in seen for i in ids if i):
                    continue
                seen.update(i for i in ids if i)
                doc = _literature_doc(rec)
                doc["country"] = iso3
                yield doc


def _stamp(root):
    files = sorted(Path(root).rglob("*.json*")) if Path(root).exists() else []
    files = [p for p in files if p.name != "_state.json"]
    return json.dumps([[str(p.relative_to(root)), p.stat().st_size] for p in files])


def build(reference_dir=None, index_path=None):
    root = Path(reference_dir or settings.reference_dir)
    index_path = Path(index_path or settings.index_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(str(tmp))
    con.executescript("""
        CREATE TABLE docs (id INTEGER PRIMARY KEY, key TEXT UNIQUE, base TEXT, kind TEXT, source TEXT, country TEXT, title TEXT, body TEXT,
                           year_start INTEGER, year_end INTEGER, geo_level TEXT, url TEXT, licence TEXT, meta TEXT);
        CREATE INDEX docs_country ON docs (country, kind);
        CREATE INDEX docs_base ON docs (base);
        CREATE VIRTUAL TABLE docs_fts USING fts5(title, body, tokenize='porter unicode61');
        CREATE TABLE info (k TEXT PRIMARY KEY, v TEXT);
    """)
    n, manifests, keys = 0, {}, set()
    for country_dir in country_dirs(root):
        primary = country_dir.name == settings.country
        seen = set()
        try:
            manifests[country_dir.name] = json.loads((country_dir / "manifest.json").read_text())
        except ValueError:
            manifests[country_dir.name] = {}
        for d in iter_corpus(country_dir, primary, seen):
            base = d["key"]
            if d["kind"] == "literature":
                # One identity per paper whichever source or country it came through, so totals count it once.
                meta = d["meta"]
                base = ("pmid:%s" % meta["pmid"]) if meta.get("pmid") else (("doi:" + meta["doi"].lower()) if meta.get("doi") else d["key"])
                if d["key"] in keys:                            # the same record already listed under another country
                    d["key"] = "%s@%s" % (d["key"], d["country"])
            if d["key"] in keys:
                continue
            keys.add(d["key"])
            cur = con.execute(
                "INSERT OR IGNORE INTO docs (key, base, kind, source, country, title, body, year_start, year_end, geo_level, url, licence, meta) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d["key"], base, d["kind"], d["source"], d["country"], d["title"], d["body"], d["year_start"], d["year_end"], d["geo_level"],
                 d["url"], d["licence"], json.dumps(d["meta"], ensure_ascii=False)))
            if cur.rowcount:
                con.execute("INSERT INTO docs_fts (rowid, title, body) VALUES (?,?,?)", (cur.lastrowid, d["title"], d["body"]))
                n += 1
    con.execute("INSERT INTO info VALUES ('stamp', ?)", (_stamp(root),))
    con.execute("INSERT INTO info VALUES ('manifest', ?)", (json.dumps(manifests.get(settings.country, {})),))
    con.execute("INSERT INTO info VALUES ('manifests', ?)", (json.dumps(manifests),))
    con.commit()
    con.close()
    tmp.replace(index_path)
    return n


def connect():
    """Open the index, (re)building it if the corpus files changed."""
    root = settings.reference_dir
    path = Path(settings.index_path)
    with _lock:
        fresh = False
        if path.exists():
            con = sqlite3.connect(str(path))
            try:
                row = con.execute("SELECT v FROM info WHERE k='stamp'").fetchone()
                fresh = bool(row) and row[0] == _stamp(root)
            except sqlite3.Error:
                fresh = False
            con.close()
        if not fresh:
            build(root, path)
    con = sqlite3.connect(str(path))
    con.row_factory = sqlite3.Row
    return con


def _row(r):
    d = dict(r)
    d["meta"] = json.loads(d.get("meta") or "{}")
    d["source_label"] = SOURCE_LABELS.get(d["source"], d["source"])
    return d


def search(query, kind=None, limit=10, source=None, country=None, exclude_country=None):
    terms = expand(tokenize(query))
    if not terms:
        return []
    match = " OR ".join('"%s"' % t for t in terms)
    sql = ("SELECT d.*, bm25(docs_fts, 8.0, 1.0) AS score, snippet(docs_fts, 1, '', '', ' … ', 48) AS snippet "
           "FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid WHERE docs_fts MATCH ?")
    args = [match]
    if kind:
        sql += " AND d.kind = ?"
        args.append(kind)
    if source:
        sql += " AND d.source = ?"
        args.append(source)
    if country:
        sql += " AND d.country = ?"
        args.append(country)
    if exclude_country:
        sql += " AND d.country != ?"
        args.append(exclude_country)
    sql += " ORDER BY score LIMIT ?"
    args.append(limit * 2)
    con = connect()
    try:
        out, bases = [], set()
        for r in con.execute(sql, args):           # one paper listed under two countries is returned once
            if r["base"] in bases:
                continue
            bases.add(r["base"])
            out.append(_row(r))
            if len(out) >= limit:
                break
        return out
    finally:
        con.close()


def search_indicators(query, limit=6, national_only=False, country="primary"):
    """Indicator search re-ranked towards series with more years of data, keeping some source diversity.

    BM25 alone favours short, narrowly worded survey items that often exist for one or two surveys only.
    """
    hits = search(query, kind="indicator", limit=80, country=settings.country if country == "primary" else country)
    if national_only:
        hits = [h for h in hits if h["geo_level"] == "national"]
    for h in hits:
        years = {o["year"] for o in h["meta"].get("observations") or [] if o.get("year")}
        h["n_years"] = len(years)
        h["rank"] = h["score"] * (1 + 0.15 * min(len(years), 10))   # bm25 scores are negative; lower is better
        title = h["title"].lower()
        if (title.startswith("number of") or "unweighted" in title or " ci lower bound" in title or " ci upper bound" in title
                or title.endswith(": total") or title.endswith(": missing")):
            h["rank"] *= 0.3                                         # survey denominators and bounds, not the indicator itself
    hits.sort(key=lambda h: h["rank"])
    other = [h for h in hits if h["source"] != "dhs"][:max(1, limit // 3)]
    rest = [h for h in hits if h not in other][:limit - len(other)]
    return sorted(other + rest, key=lambda h: h["rank"])


def search_literature(query, place="", limit=10, country="primary", exclude_country=None):
    """Literature search on the subject terms only; a place name lifts a matching record but cannot match on its own.

    Searching on place names directly retrieves anything set there, whatever the topic.
    """
    hits = search(query, kind="literature", limit=max(40, limit * 4), exclude_country=exclude_country,
                  country=None if exclude_country else (settings.country if country == "primary" else country))
    places = [t for t in tokenize(place) if len(t) > 3]
    for h in hits:
        text = (h["title"] + " " + h["body"]).lower()
        h["place_match"] = [t for t in places if t in text]
        h["rank"] = h["score"] * (1.4 if h["place_match"] else 1.0)
    hits.sort(key=lambda h: h["rank"])
    return hits[:limit]


def get(key):
    con = connect()
    try:
        r = con.execute("SELECT * FROM docs WHERE key = ?", (key,)).fetchone()
        return _row(r) if r else None
    finally:
        con.close()


def stats():
    con = connect()
    try:
        rows = con.execute("SELECT country, kind, source, COUNT(*) n, MIN(NULLIF(year_start, 0)) y0, MAX(year_end) y1 FROM docs "
                           "GROUP BY country, kind, source ORDER BY country, kind, source").fetchall()
        manifests = json.loads(con.execute("SELECT v FROM info WHERE k='manifests'").fetchone()[0])
        unique = con.execute("SELECT COUNT(DISTINCT base) FROM docs").fetchone()[0]
    finally:
        con.close()
    names = {iso: (m.get("country_name") or iso) for iso, m in manifests.items()}
    every = [dict(r, label=SOURCE_LABELS.get(r["source"], r["source"]), country_name=names.get(r["country"], r["country"])) for r in map(dict, rows)]
    order = sorted(names, key=lambda c: (c != settings.country, c))
    countries = [{"iso3": c, "name": names[c], "total": sum(g["n"] for g in every if g["country"] == c),
                  "literature": sum(g["n"] for g in every if g["country"] == c and g["kind"] == "literature"),
                  "indicators": sum(g["n"] for g in every if g["country"] == c and g["kind"] == "indicator"),
                  "updated": manifests[c].get("updated", "")} for c in order]
    groups = [g for g in every if g["country"] == settings.country]        # the primary country's breakdown
    years = [g["y0"] for g in every if g["y0"]] + [g["y1"] for g in every if g["y1"]]
    return {"groups": groups, "all_groups": every, "countries": countries, "total": unique, "listed": sum(g["n"] for g in every),
            "primary_total": sum(g["n"] for g in groups), "manifest": manifests.get(settings.country, {}), "manifests": manifests,
            "year_min": min(years) if years else None, "year_max": max(years) if years else None}


def list_indicators(source=None, q=None, limit=400):
    if q:
        return search(q, kind="indicator", source=source, limit=limit)
    con = connect()
    try:
        sql, args = "SELECT * FROM docs WHERE kind='indicator' AND country = ?", [settings.country]
        if source:
            sql += " AND source = ?"
            args.append(source)
        sql += " ORDER BY source, title LIMIT ?"
        args.append(limit)
        return [_row(r) for r in con.execute(sql, args)]
    finally:
        con.close()


if __name__ == "__main__":
    print("indexed %d documents" % build())
