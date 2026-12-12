# Architecture

This document records the repository assessment, the system architecture, the data model, the
agent design, the external data requirements and the trade-offs made in the first working version.

## 1. Repository assessment

The project started from an empty repository (a one-line README). There was no existing code,
stack or dependency to preserve. The development machine had Python 3.9 and Node, and no Docker or
PostgreSQL, which shaped two first-version choices described under *Trade-offs*.

## 2. What the first version is

One prioritised pipeline, working end to end:

```
Community Profile → Problem Validation → Needs Assessment → Contextual Analysis
                  → Evidence Review → Intervention Curation → Evaluation
```

Each stage has two layers, produced in this order:

| Layer | Produced by | Contains | Always available |
|---|---|---|---|
| **Structured checks** | ordinary code over the records | coverage and gaps, evidence inventory, the verdict ceiling, corpus retrieval, readiness flags | yes |
| **Generated analysis** | the model, from the same records | findings, hypotheses, alternatives, each citing what it rests on | only with model credentials |

The generated layer is passed through evidence verification before it is stored. A run with both
layers is `complete`; with checks only it is `partial` and says so on every page and in the report.

## 3. Components

```
chi/
  config.py            environment-based settings
  models.py            SQLAlchemy models, provenance vocabularies, audit helper
  reference/
    harvest.py         builds data/reference/<ISO3>/ from public APIs (stdlib only)
    index.py           SQLite FTS5 retrieval index derived from the corpus
  llm/
    provider.py        provider interface, Claude implementation, identifier redaction
    prompts.py         shared brief and one task description per stage
  pipeline/
    stages.py          the seven stages, their recording slots, criteria, verdicts
    schemas.py         structured output schema per stage (Pydantic)
    engine.py          gating, structured checks, prompt assembly, execution
    verify.py          evidence verification of generated output
    render.py          display blocks and the 21-section report
  web/
    app.py             FastAPI: HTML dashboard and JSON API
    charts.py          server-rendered SVG charts from source series
    templates/, static/
  batch.py             runs investigations from YAML files (what the GitHub workflow calls)
  site.py              builds the static site published to GitHub Pages (app shell, search index, series files, reports)
  ask.py               answers a question from the repository's data (what the `ask` workflow calls)
investigations/<slug>/ investigation.yaml (inputs) and output/run.json (results)
data/reference/<ISO3>/ the version-controlled reference corpus
tests/                 unit and end-to-end tests on a synthetic fixture corpus
```

Request flow for a stage run:

```
POST run ─► gate() ──blocked──► reasons shown, nothing runs
              │
              ▼
        structured_checks()        (records + reference index; may add corpus items to the evidence library)
              │
              ▼
        build_prompt()             (facts with F-refs and provenance, evidence with E-refs, earlier outputs)
              │
              ▼
        provider.generate()        (Claude, structured output validated against the stage schema)
              │
              ▼
        verify()                   (citations checked, unsupported claims downgraded, flags recorded)
              │
              ▼
        StageRun saved + AuditEvent
```

## 4. Data model

| Table | Purpose |
|---|---|
| `investigations` | place, the concern as reported, who reported it, target population, objectives |
| `evidence` | one source: kind, title, author, date, URL, geographic scope, method, limitations, content, origin (person / upload / reference corpus), and whether a person has checked it against the original |
| `facts` | one human-entered statement, placed in a stage slot, with a provenance class (`verified`, `historical`, `estimated`, `community_reported`, `missing`), an as-of date and an optional link to evidence |
| `stage_runs` | output of one stage run: checks, analysis, verification flags, the refs that were available, model and status |
| `reviews` | qualified human review of a run: reviewer, role, decision, notes |
| `audit_events` | append-only trail: fact recorded, evidence added or checked, run started / blocked / finished, review recorded |

Refs are stable short ids: `E12` is evidence 12, `F7` is fact 7. Generated analysis can cite only these.

A fact recorded as `verified` with no evidence attached is treated, displayed and prompted as
unverified. `missing` is a first-class value so that a known unknown is never read as a fact.

The schema is plain SQLAlchemy and runs on SQLite by default; set `CHI_DATABASE_URL` for PostgreSQL.

## 5. Safeguards implemented in code

| Rule | Where it is enforced |
|---|---|
| Never rush to an intervention | `engine.gate`: a stage runs only when every earlier stage is complete, partial or explicitly marked unavailable with a reason |
| Never recommend without examining history | `engine.gate`: intervention curation stays locked until previous interventions are recorded, or it is recorded that none were found and where the search looked |
| A reported problem is not a verified need | `engine.verdict_ceiling`: "supported" requires measured evidence at community, municipality or district level; the model's proposed verdict is capped, and "contradicted" requires an evidence-backed contradicting finding |
| Never invent references | `verify.verify`: any cited ref that does not exist in the investigation is removed and flagged |
| A hypothesis is not a finding | `verify.verify`: a claim without a valid source is reclassified as a hypothesis and held to low confidence; claims resting only on sources no person has checked cannot be high confidence |
| National data is not local data | corpus items enter the library with scope `national` / `province` and a limitation note; charts are labelled national context |
| Report missing data | empty slots are listed as gaps; unavailable and partial stages appear under report section 20 |
| No single winner | the intervention schema has per-criterion ratings with rationale and no total; the comparison table has no score column |
| Human review | intervention output is marked unreviewed in the report until a review is recorded |
| Audit trail | every write and run appends an `audit_events` row |

## 6. Agent architecture

The first version implements the agents as stages of one orchestrated workflow rather than as
autonomous agents. The mapping to the intended multi-agent design:

| Intended agent | First-version implementation |
|---|---|
| Orchestrator | `pipeline/engine.py` (gating, ordering, context assembly) |
| Community Context | stage 1 schema and task |
| Public Health Epidemiology, Problem validation | stage 2, plus `verdict_ceiling` and national series from the corpus |
| Needs Assessment | stage 3 |
| Historical Research, Sociocultural, Political and Policy, Root Cause | stage 4 (one call, separate output sections) |
| Scientific Evidence | stage 5: retrieval from the reference index, then appraisal |
| Intervention Design, Prevention Strategy, Health Economics | stage 6 |
| Monitoring and Evaluation | stage 7 |
| Evidence Verification | `pipeline/verify.py`, deterministic, runs on every generated output |
| News and Current Events | not implemented; recent developments are entered by a person with date and source |

Each stage has a defined responsibility (its task text), a structured input (the assembled prompt
context), a structured output (its schema), a source-attribution requirement (the Finding type) and
uncertainty reporting (basis, confidence, caveat, gaps). Splitting stage 4 into separate agents, and
adding a model-based verification pass and live web research, are roadmap items.

### Retrieval-augmented generation

`reference/index.py` builds a SQLite FTS5 index over the corpus: one document per indicator series
and one per literature record, ranked with BM25 and Porter stemming. Retrieval feeds three places:
the Evidence Review stage (top literature and indicator matches are added to the investigation's
evidence library with their provenance), the national-context charts in Problem Validation, and the
Reference Library's "Answer from sources", which generates a cited answer from retrieved documents
and reports what they do not cover.

Retrieval is lexical. It matches shared terms, not meaning. Queries are expanded with British and
American spelling variants and a short list of standard equivalents (antenatal / prenatal,
immunisation / vaccination), literature is matched on subject terms with a boost for records that
name the district or province, and survey denominators are ranked below the indicators they
belong to. Other synonyms are still missed. It was chosen
because it needs no embedding model or vector service, runs offline, and its ranking can be
inspected. An embedding index (pgvector) alongside it is a roadmap item.

## 7. External APIs and data

| Service | Used for | Key needed |
|---|---|---|
| Claude, via the Claude Code tool | generated analysis and cited answers | no API key; a Claude subscription sign-in or token |
| Claude API (Anthropic) | the same, when an API key is available | yes |
| World Bank Indicators API | harvest of national indicator series | no |
| WHO GHO OData API | harvest of national indicator series | no |
| The DHS Program API | harvest of survey estimates, national and subnational | no |
| Europe PMC REST API | harvest of MEDLINE literature records | no |

Not yet integrated: DHIS2 / HMIS, national statistics office and census data, ministry policy
documents, news and web research, PubMed full text. See `docs/ROADMAP.md`.

## 8. JSON API

Interactive documentation is served at `/docs` (OpenAPI at `/openapi.json`).

| Method and path | Purpose |
|---|---|
| `GET /api/health` | status, whether a model is configured, corpus size |
| `GET, POST /api/investigations` | list, create |
| `GET /api/investigations/{id}` | one investigation with stage statuses |
| `POST /api/investigations/{id}/facts` | record a fact |
| `POST /api/investigations/{id}/evidence` | add a source |
| `POST /api/investigations/{id}/stages/{stage}/run` | run a stage; `409` with reasons when it is locked |
| `GET /api/investigations/{id}/stages/{stage}` | latest run and what blocks it |
| `GET /api/investigations/{id}/report` | the 21-section report as JSON |
| `GET /api/reference/search?q=` | search the reference corpus |
| `GET /api/reference/stats` | corpus coverage and manifest |

## 9. Trade-offs and assumptions

- **Server-rendered dashboard instead of Next.js.** One Python process serves the API and the UI.
  This keeps the first version to a single deployable with no build step. The JSON API is complete
  enough for a separate Next.js front end to be added without changing the back end.
- **SQLite instead of PostgreSQL + PostGIS + pgvector.** Zero setup, and the models are portable.
  Geographic queries and maps need PostGIS and boundary data, and are not in this version.
- **Lexical retrieval instead of embeddings.** See above.
- **Stages instead of autonomous agents.** A fixed, inspectable workflow was prioritised over agent
  autonomy, as the brief asks.
- **The corpus is national.** It gives benchmarks and context. It cannot establish a local need, and
  the platform is built so that it is never used that way.
- **No PDF upload or server-side PDF export.** Plain-text uploads only; the report prints to PDF
  from the browser.
- **Access control is a single shared token.** Role-based access is not implemented.
- **Literature study location is not classified.** Corpus literature enters the library with scope
  `unknown` until a person sets it.
