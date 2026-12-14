# Reference data

The reference corpus is the platform's long-run memory for a country: three decades of public
indicator series and published literature, harvested from source APIs and kept under version
control so that every change to it is reviewable.

It is **national and regional** data. It supplies context, benchmarks and prior research. It does
not measure any particular community and is never treated as local evidence: corpus items enter an
investigation with scope `national` or `province`, a limitation note, and "not yet checked".

## Current Nepal corpus

Harvested 2026-12-12. `manifest.json` is authoritative; this table is a convenience copy.

| Source | Records | Coverage |
|---|---|---|
| World Bank Open Data | 85 national indicator series | 1990–2025 |
| WHO Global Health Observatory | 86 national indicator series | 1990–2025 |
| The DHS Program | 3,529 national indicator series and 38 with regional / provincial breakdowns | six surveys: 1996, 2001, 2006, 2011, 2016, 2022 |
| Europe PMC (MEDLINE) | 10,218 literature records; abstract text stored for 5,554, withheld for 3,797 that are not openly licensed, none published for the rest | 1995–2026 |

Requested but not returned by the source: 2 World Bank series, 10 WHO codes and 1 DHS indicator,
each listed with the reason in the manifest.

## Countries and scale

The corpus holds one primary country and five comparison countries. The primary country is what
investigations and answers are about; the others show how the same problem looked, and what was
done, elsewhere.

| Role | Country | Why it is here |
|---|---|---|
| Primary | Nepal | every indicator series and all the literature that could be found |
| Comparison | India, Bangladesh | neighbours that have faced the same problems with similar systems |
| Comparison | Thailand | widely studied for universal health coverage |
| Comparison | Ethiopia | widely studied for its community health extension programme |
| Comparison | United Kingdom | a high-income system with a large public-health evidence base |

Live totals per country are on the site's Explore page and in each `manifest.json`. The target is
about 50,000 documents per country. Comparison countries are capped at 50,000 literature records
each; where more exist, the public-health subset is used and the same number of records is taken
from every publication year, so the sample is not skewed to one period.

Literature comes from three sources, and a paper held by more than one is indexed once (matched by
DOI and PubMed id), keeping the richest record:

| Source | What is stored | Limits |
|---|---|---|
| Europe PMC | record, MeSH terms, abstract where openly licensed | slow to harvest |
| OpenAlex | record, topic, keywords, abstract where openly licensed; includes social-science research | about 13,000 records a day without a key, so it is filled in by the daily workflow |
| PubMed | record, MeSH terms. **No abstract is stored** | none |

For PubMed records the abstract is read from PubMed at the moment an answer is written and passed to
the model; it is never saved to the repository. That keeps the repository to material it may
redistribute while still letting answers draw on the abstracts.

Add or change countries in the `PLAN` lists at the top of `chi/reference/pubmed.py` and
`chi/reference/openalex.py`, then run:

```bash
python -m chi.reference.pubmed --plan
```

```bash
python -m chi.reference.openalex --plan
```

Both resume where they stopped. The `harvest literature` workflow runs them every day until every
set is complete.

## Layout

```
data/reference/<ISO3>/
  manifest.json                 what was harvested, when, from where, and what the sources did not return
  indicators/
    worldbank.jsonl             one line per indicator series
    who_gho.jsonl
    dhs_national.jsonl
    dhs_subnational.jsonl       regional / provincial breakdowns for key indicators
  literature/
    <year>.jsonl                Europe PMC, one line per article, by publication year
  literature_pubmed/
    <year>.jsonl                PubMed records (no abstracts)
  literature_openalex/
    <set>-<year>.jsonl          OpenAlex works: set is "health" or "social"
```

`manifest.json` is the authoritative summary: counts, year coverage, the literature query, survey
ids, and under `requested_but_unavailable` every series that was asked for and not returned.

## Sources

| Source | What is harvested | API |
|---|---|---|
| World Bank Open Data | annual national series from 1990 for a fixed list of health, demographic, WASH, education and poverty indicators | `api.worldbank.org/v2` |
| WHO Global Health Observatory | national series from 1990 for a fixed list of indicator codes, including sex / age / residence breakdowns as published | `ghoapi.azureedge.net/api` |
| WHO Immunization Data portal | for each routine vaccine and year: administrative coverage and official coverage as the government reported them on the WHO/UNICEF Joint Reporting Form, and the WHO/UNICEF estimate (WUENIC); the year each vaccine entered the national schedule | `xmart-api-public.who.int/WIISE` |
| The DHS Program | every national indicator from every Demographic and Health Survey for the country, plus subnational breakdowns for about 40 key indicators | `api.dhsprogram.com/rest/dhs` |
| Europe PMC | MEDLINE records with the country name in the title, from 1995 | `ebi.ac.uk/europepmc/webservices/rest` |

The indicator lists are at the top of `chi/reference/harvest.py`. Extend them there and re-run.

## Record formats

Indicator series:

```json
{"source": "worldbank", "code": "SH.STA.MMRT", "country": "NPL", "geo_level": "national",
 "name": "...", "definition": "...", "source_org": "...", "url": "...", "retrieved": "YYYY-MM-DD",
 "licence": "...", "observations": [{"year": 1990, "value": 0.0}]}
```

WHO observations add `display`, `low`, `high` and `dims`. DHS observations add `survey`, `by`
(the reference period or sub-question), confidence bounds where published, and for subnational
series `group` and `label`.

Literature:

```json
{"id": "MED:12345", "pmid": "...", "pmcid": "...", "doi": "...", "title": "...", "authors": "...",
 "journal": "...", "year": 2015, "pub_types": [], "mesh": [], "keywords": [], "open_access": true,
 "licence": "cc by", "abstract": "... or null", "abstract_withheld": false, "cited_by": 0,
 "url": "https://europepmc.org/article/MED/12345", "retrieved": "YYYY-MM-DD"}
```

## What is deliberately not stored

- **Abstracts of articles without an open licence.** Abstract text is kept only when Europe PMC
  reports a Creative Commons licence for the article. Otherwise `abstract` is null,
  `abstract_withheld` is true, and retrieval works from the title, journal and index terms. The
  platform tells the reader to consult the source.
- **Full text.** Not harvested.
- **Projections.** Some WHO series include projected values for future years. They stay in the
  JSONL as published but are excluded from the search index and from charts.

## Known limits of the corpus

- The literature query is "country name in the title". Studies set in the country that do not name
  it in the title are missed, and titles naming it for another reason are included.
- Study location within the country is not classified.
- Indicator definitions and methods change between survey rounds and estimate revisions. A series is
  what the source currently publishes, not a guarantee of comparability across years.
- Modelled estimates (for example maternal mortality) are estimates and are revised by the source.
- There is no district or municipal data here. HMIS / DHIS2, census and municipal sources are on the
  roadmap.

## Terms of use

Each source keeps its own terms. They are recorded per record (`licence`) and per source in the
manifest. As understood at the time of writing:

| Source | Terms |
|---|---|
| World Bank Open Data | Creative Commons Attribution 4.0 |
| WHO Global Health Observatory | CC BY-NC-SA 3.0 IGO unless a dataset states otherwise |
| WHO Immunization Data portal | CC BY-NC-SA 3.0 IGO unless a dataset states otherwise |
| The DHS Program | indicator data from the public API; attribution to The DHS Program required |
| Europe PMC | bibliographic metadata is freely reusable; abstracts stored only under the article's own Creative Commons licence, recorded per record |

**Owner action:** confirm these terms against the sources' current pages before relying on this
repository being public, and before any commercial use. WHO's licence is non-commercial.

Suggested attribution: *World Bank Open Data; WHO Global Health Observatory; The DHS Program
(ICF); Europe PMC. Harvested by the Community Health Intelligence project on the date in the manifest.*

## Refreshing

```bash
python -m chi.reference.harvest --iso3 NPL --dhs NP --name Nepal
```

Add `--only worldbank who_gho dhs europepmc` to refresh a subset. A literature year that fails to
download keeps its existing file and is listed under `years_that_failed_this_run`.

The `refresh reference data` workflow re-harvests the indicator series for all six countries every
quarter and on demand, commits them, and rebuilds the site. A series a source fails to return keeps
its previous copy.

The search index (`var/reference_index.sqlite`) is derived from these files and rebuilt
automatically when they change.

## Policies and laws (`data/policies/`)

A short, sourced list of dated laws, policies and programmes for the countries in the corpus, and a
few global frameworks. It is not harvested from an API: each entry was found by a web search, read on
the page given in `source_url`, and then fetched a second time by an independent check that looked
for the year in the page (`link_check`). PDFs answered but were not re-read by machine; journal
articles that refuse automated readers were checked through Europe PMC's copy of the same article.

No person has yet compared these entries with the original documents. An entry without a `source_url`,
an id, a title or a year is ignored by the platform (`chi.lenses.load_policies`). To add one, append
it to a file in `data/policies/` with the page that states its date.
