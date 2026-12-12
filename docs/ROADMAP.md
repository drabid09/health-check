# Roadmap and outstanding work

Status of the ten development phases. "Done" means implemented and covered by tests.

| Phase | Scope | Status |
|---|---|---|
| 1 | Repository assessment, architecture, dashboard, project structure | Done |
| 2 | Community profiling and problem identification | Done (stages 1–2) |
| 3 | Needs assessment and problem validation | Done (stages 2–3) |
| 4 | Historical research and evidence retrieval | Partly: reference corpus and retrieval done; historical projects are recorded by hand |
| 5 | Sociocultural, political and economic analysis | Done as sections of stage 4 |
| 6 | Root cause analysis and holistic synthesis | Partly: root causes and interactions in stage 4; no diagrams |
| 7 | Intervention curation and prevention intelligence | Done (stage 6); prevention is an approach tag, not a separate module |
| 8 | Monitoring, evaluation and reporting | Done (stage 7, 21-section report) |
| 9 | Advanced agent orchestration and integrations | Partly: GitHub automation (form intake, pipeline runs, Pages site) done; agents not started |
| 10 | Security, testing, deployment, documentation | Partly: tests, CI, docs done; see security gaps below |

## Not verified

- **Generated analysis has not run against a live model.** Both routes (the Claude Code sign-in and
  the Claude API) are tested with stand-ins only, because no credentials were available. Check the
  first real run; large schemas (stage 6) are the most likely place for a fix.
- The Dockerfile has not been built.

## Next

1. Run the pipeline with live credentials on a real investigation; tune prompts and schemas.
2. Historical intervention database: harvest programme records (MoHP, DoHS annual reports, NHRC,
   development partner registries) with the fields in the brief, instead of manual entry.
3. Policy register and news intelligence with dated, sourced entries (web research agent).
4. Local data connectors: DHIS2 / HMIS, census and NSO tables, municipal profiles.
5. Maps: PostGIS, administrative boundaries, facility locations.
6. Embedding retrieval alongside BM25; chunked full-text for open-access articles.
7. Separate agents for stage 4 dimensions and a model-based verification pass that challenges
   unsupported or conflicting claims.
8. Root-cause and causal-loop diagrams, stakeholder maps, intervention timelines.
9. PDF and spreadsheet upload with text extraction; server-side PDF export.
10. Accounts, roles, CSRF protection, retention policies, consent records.
11. Next.js front end on the existing JSON API, if a richer client is wanted.
12. Classify study location for corpus literature (district / province) at harvest time.
