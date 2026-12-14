# Community Health Intelligence

Community-centred public health intelligence and decision support. It helps public health
practitioners investigate a reported concern in a specific community, establish whether it is a
real need, and only then curate interventions that fit that community.

> Understand the community. Validate the need. Investigate the system. Respect the culture.
> Evaluate the evidence. Curate the intervention. Measure the impact.

This is not a healthcare chatbot, not a diagnostic tool, and not a system that turns a problem
statement into a recommendation. It works at population level and every output is decision support
for qualified people, not a decision.

## Why it exists

Communities are regularly given interventions for problems they do not have. A municipality reports
low use of maternal health services, an awareness campaign follows, and the actual barrier, which
might be distance, cost, who decides in the household, or how women were treated last time, is left
untouched. The reported problem was accepted as the need, and the intervention was chosen before
the community was understood.

The platform is built to slow that down in the right places:

- the concern as reported is treated as a claim to investigate
- a problem is marked as supported only by measured local evidence, never by national figures
- the kinds of need (observed, expressed, felt, normative, comparative, underlying) are separated,
  and the disagreements between them are the finding
- statements about culture are hypotheses until the community confirms them
- intervention alternatives are locked until the earlier analysis exists and previous attempts have
  been examined
- nothing generated can cite a source that is not on file, and unsupported claims are labelled as
  hypotheses

## What it does today

One pipeline, working end to end:

| # | Stage | Question it answers |
|---|---|---|
| 1 | Community Profile | Who is this community, and what is actually known about it? |
| 2 | Problem Validation | Is the reported concern a genuine public health problem here? |
| 3 | Needs Assessment | What is the actual unmet need, and whose need is it? |
| 4 | Contextual Analysis | What sustains the problem, and what has already been tried? |
| 5 | Evidence Review | What does the evidence say, and does it apply here? |
| 6 | Intervention Curation | Which interventions fit this community, and why? |
| 7 | Evaluation | How will we know whether it worked, and for whom? |

Around the pipeline:

- **Evidence library** per investigation, with source metadata, geographic scope and a record of
  whether a person has checked each source against the original.
- **Reference corpus**: three decades of public data and literature for the configured country,
  version-controlled in this repository (see below), with keyword retrieval over it.
- **Retrieval-augmented generation**: the Evidence Review stage and the Reference Library answer
  from retrieved documents and cite them.
- **Investigation report** in 21 sections, printable to PDF, that states what has not been produced.
- **Audit trail** of every input, run, verification change and review.
- **JSON API** with interactive documentation at `/docs`.

### Two modes

| Mode | When | What a stage run produces |
|---|---|---|
| Structured checks only | no model credentials | coverage and gaps, evidence inventory, verdict ceiling, corpus retrieval, readiness flags |
| With generated analysis | Claude credentials configured | the above, plus cited findings, hypotheses, alternatives and frameworks, passed through evidence verification |

The current mode is shown in the sidebar and on every run. Nothing is presented as analysis when
no model produced it.

## For Genji Saurav: the lenses a figure is viewed through

Genji, a number on this site is never just a number. Before you rely on one, the **Lenses** page
(`#/lenses`) lets you look at it from six directions. Each lens answers one question.

| Lens | The question it answers | Where on the page |
|---|---|---|
| **Owner** | Who published this figure, and does another owner give a different one? A national survey, the government's own records, and an international estimate are three different things. | Data differences, "By owner" |
| **Year** | Has the gap between owners narrowed or widened from one survey round to the next? | Data differences, "By year" |
| **Period** | What stretch of time does the figure look back over? The same survey gives one answer for births in the last two years and another for the last five. | Data differences, "By period" |
| **Place** | What does the national figure hide? Provinces can sit far apart on the same indicator. | Data differences, "By place" |
| **Trend** | How far and how fast has it moved, here and in the other countries? | Trends |
| **Policy** | Which law, policy or programme began when, at which level of government, and what did the indicator do before and after? | Policies and laws; Policy against data |

How to read each one:

- **Owner.** The site pairs the same indicator from two owners and shows both lines and the gap in
  every year. For Nepal it holds 30 such pairs. A gap is not an error. A survey counts
  what families report; government records count doses given against a target population that may
  be under-counted (which is how coverage passes 100%); an international estimate is a model
  fitted through both. The note under each pair says which is which.
- **Year.** One grid, one column per survey round. Blue means the international estimate sits below
  the survey, red above, and darker means further apart.
- **Period.** International tables do not always say which look-back window they used, and some
  switch between rounds. That alone can add several points to an apparent rise.
- **Place.** Provincial values come from the latest survey. The repository holds no district or
  municipality figures, so this lens stops at the province.
- **Trend.** Change runs from the first figure in or after 2000 to the latest, with the steady
  yearly rate that would produce it and the country's rank among those held. It describes the
  series; it is not a tested trend.
- **Policy.** 78 dated laws, policies and programmes are held (Bangladesh 10, Ethiopia 11, United Kingdom 13, India 12, Nepal 16, Thailand 8, global frameworks 8), plus the year
  each vaccine entered each country's schedule. Every entry links the page its date was read from.

Four cautions that apply to every lens:

1. **Policy against data shows timing, not cause.** An indicator that improved after a law began
   may have been improving anyway. The page puts the pace before beside the pace after for that
   reason, and says so on every chart.
2. **Some series cannot show a policy at all.** Several international series are published as a
   smoothed trend line, not as separate yearly measurements. A turn in one year cannot appear in
   them. The page marks these.
3. **A state or provincial measure is not set against a national figure.** They are listed, but the
   repository holds national series only.
4. **The policy list is short and machine-read.** Each date was found by an automated search and
   then checked by a second automated pass that fetched the source again. No person has yet compared
   them with the original documents. It is a starting list, not a register of law.

What is not in the lenses, because it is not in the repository: Nepal's own health information
system reports (HMIS) and the 2021 census. The government figures that are held are the ones Nepal
reports to WHO and UNICEF each year on immunisation and tuberculosis.

## Reference corpus

`data/reference/NPL/` holds the Nepal corpus, harvested from public APIs. Nothing in it is
generated or estimated by this project; each record carries its source, URL and retrieval date.

| Source | Content | Years |
|---|---|---|
| World Bank Open Data | national indicator series: demography, mortality, service coverage, nutrition, disease, financing, workforce, WASH, education, poverty | 1990 onward |
| WHO Global Health Observatory | national indicator series, with sex and age breakdowns where published | 1990 onward |
| The DHS Program | Demographic and Health Survey estimates, all national indicators, and regional / provincial breakdowns for key indicators | surveys from 1996 onward |
| WHO Immunization Data | immunisation coverage three ways: the government's administrative records, the government's official figure, and the WHO/UNICEF estimate; and the year each vaccine entered the schedule | 1980 onward |
| Europe PMC (MEDLINE) | literature records with "Nepal" in the title; abstract text only for openly licensed articles | 1995 onward |

As harvested on 2026-12-12: 85 World Bank series, 86 WHO series, 3,529 DHS national series (38 also
by region or province) from six surveys, and 10,218 literature records, 5,554 of them with abstract
text. About 13,900 searchable documents in all. Exact counts, the literature query, and every
requested series the sources did not return are in `data/reference/NPL/manifest.json`. Terms of use are in `docs/REFERENCE_DATA.md`.

The corpus is national and regional. It provides context and benchmarks; it does not measure any
particular community, and the platform labels it accordingly everywhere it appears.

Refresh or build another country:

```bash
python -m chi.reference.harvest --iso3 NPL --dhs NP --name Nepal
```

The `refresh reference data` GitHub Actions workflow runs the same command monthly and commits the
result to main. A source that is down keeps the copy on file.

## Run it on GitHub, with no install and no API key

The website is an assistant: ask a question by typing or speaking, and it answers from the data in
this repository with interactive charts and sources straight away, followed by a written, cited
answer from Claude about a minute later. GitHub is the only backend:

- **Site:** https://drabid09.github.io/health-check/
- **Start an investigation:** fill in the [investigation form](https://github.com/drabid09/health-check/issues/new?template=investigation.yml).
  GitHub creates the investigation file, runs the seven stages, commits the results and updates the site.
- **It converses and does not dead-end:** it answers greetings, corrects misspellings and says so, asks which
  meaning you intend when a word is broad, and remembers the conversation for follow-ups.
- **Gaps resolve themselves:** when the data cannot answer something, a task is opened automatically, the
  sources are searched, what is found is added to the repository, and the answer is rewritten.
- **Full analysis:** describe a problem and get it worked through from eight perspectives, with what was
  done about it in five comparison countries, concrete options and steps, and what to find out first.
- **Explore:** every indicator series and paper for six countries, searchable and chartable in the page,
  with the same indicator compared across countries.
- **Add what you learn:** edit `investigations/<slug>/investigation.yaml` on GitHub and commit. It re-runs.

Generated analysis uses a Claude subscription through the Claude Code tool rather than an API key.
It needs one repository secret, set once with two commands; until then the automation publishes
structured checks only. See [docs/AUTOMATION.md](docs/AUTOMATION.md).

Everything on GitHub is public. Do not record anything that identifies a person.

## Quick start (local app)

```bash
git clone https://github.com/drabid09/health-check.git
cd health-check
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m chi
```

Open http://127.0.0.1:8000. The search index is built from the corpus on first use.

To enable generated analysis locally without an API key, sign in to the Claude Code tool once
(run `claude`, then `/login`) and restart the app. It is detected automatically. An
`ANTHROPIC_API_KEY`, if you have one, takes precedence.

Configuration is by environment variable or a local `.env` file. `.env.example` documents every
setting. Run the tests with:

```bash
.venv/bin/python -m pytest
```

## Technology

| Layer | Choice |
|---|---|
| Application | Python 3.9+, FastAPI, Jinja2 server-rendered dashboard, no front-end build step |
| Storage | SQLAlchemy; SQLite by default, PostgreSQL by connection string |
| Retrieval | SQLite FTS5 (BM25, Porter stemming) over the version-controlled corpus |
| Analysis | Claude, through the Claude Code sign-in (no API key) or the Claude API; pluggable provider interface |
| Automation | GitHub Actions runs investigations from files and deploys a static site to GitHub Pages |
| Charts | server-rendered SVG from source series |
| CI | GitHub Actions: tests on Python 3.12 and 3.13; scheduled corpus refresh |

The brief preferred Next.js, PostgreSQL with PostGIS and pgvector, and a multi-agent design. The
first version uses simpler equivalents so that the whole pipeline works with one process and no
services. `docs/ARCHITECTURE.md` explains each trade-off and what moving to the fuller stack involves.

## Known limitations

- **Generated analysis has not yet run against a live model.** Neither route (Claude Code sign-in or
  API key) had credentials during development, so both are covered by stand-in tests only. Check
  the first real run carefully.
- The corpus is national and regional. Local data must be added by the people running an investigation.
- Retrieval is keyword-based. It handles spelling variants and a few standard equivalents, and misses other synonyms.
- Previous interventions, policies and recent developments are entered by hand. There is no web
  research, news monitoring or DHIS2 connection yet.
- No maps or geographic analysis.
- Uploads are plain text only. The report exports to PDF through the browser's print dialog.
- Access control is one optional shared token. There are no accounts or roles. Do not expose the
  app to a network without `CHI_ACCESS_TOKEN` and TLS, and do not enter identifiable individuals.
- The published site is read-only reports. The interactive app (forms, evidence library, review
  sign-off, reference search) is a Python server and runs locally or on a server; see `docs/DEPLOYMENT.md`.
- GitHub's own keyless model service was retired in July 2026, so GitHub alone cannot supply a model.

## Documentation

| Document | Contents |
|---|---|
| `docs/AUTOMATION.md` | running on GitHub: the form, the workflow, the investigation file, turning on analysis |
| `docs/ARCHITECTURE.md` | repository assessment, components, data model, safeguards, agent design, API, trade-offs |
| `docs/REFERENCE_DATA.md` | corpus sources, structure, terms of use, how to refresh |
| `docs/SECURITY_AND_PRIVACY.md` | what leaves the machine, personal data, prompt injection, access control, gaps |
| `docs/DEPLOYMENT.md` | running locally, with Docker, and on a server |
| `docs/ROADMAP.md` | phase status, what is not verified, next work |
| `CONTRIBUTING.md` | setup, ground rules, adding a country or a model provider |

## Licence

The source code licence has not been chosen yet; see `LICENSE`. The reference data keeps the terms
of each source.
