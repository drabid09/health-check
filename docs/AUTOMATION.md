# Running on GitHub

GitHub runs the whole thing: it creates investigations from a form, runs the pipeline, commits the
results, and publishes the reports as a website. Nothing needs to be installed and no API key is used.

- **Site:** https://drabid09.github.io/health-check/
- **Start an investigation:** https://github.com/drabid09/health-check/issues/new?template=investigation.yml
- **Workflow:** `.github/workflows/investigations.yml`

> **Everything here is public.** The repository, the investigation files, the results and the site
> can be read by anyone. Do not record names or anything that identifies a person. For sensitive
> work, run the app privately instead (`docs/DEPLOYMENT.md`) or make the repository private.

## The website is the product

https://drabid09.github.io/health-check/ is an assistant, not a document viewer:

| In the page | What happens | Speed |
|---|---|---|
| **Ask** (type or speak) | The page searches the published index and shows the matching indicator series as interactive charts, the matching papers and investigations | instant, no sign-in |
| **Claude's written answer** | The page opens a `question` issue; the `ask` workflow retrieves sources from the repository, Claude writes a cited answer, citations are verified, and the answer is posted on the issue and committed to `answers/`. The page shows it when it arrives | about a minute |
| **Full analysis** | The same route with an `analysis` label. Claude works through the problem from eight perspectives, what was seen and done in the comparison countries, concrete options with steps, and what to find out first | two to three minutes |
| **Conversation** | Greetings and small talk are answered in the page, and on GitHub without a model call or a gap task if they arrive through the issue form. A misspelt word is corrected and the page says what it searched instead; a broad word gets "did you mean" choices; a follow-up ("and why?") is read together with the question before it | instant |
| **Gaps resolve themselves** | When Claude cannot answer part of a question from the data, it still gives a general answer marked as general knowledge, and the automation opens a `data-gap` task, searches PubMed and the WHO observatory for the missing part, adds what it finds to the repository, answers again, and closes the task. The page updates the answer in place | a few minutes, unattended |
| **Unsourced numbers are marked** | General knowledge is shown as a hypothesis. If such a statement contains a figure (a percentage, a rate, a count), verification attaches a warning that the number has no source in the repository, and records that it did | automatic |
| **Explore** | Every indicator series and paper, per country: search, filter by source, chart, table, papers per year, and the same indicator compared across countries | instant |
| **Investigations** | Reports, and a form that creates a new investigation | the pipeline takes a few minutes |
| **History** | Every past question and answer, read from the repository's issues | instant |

All data comes from this repository. The page talks only to this site and to `api.github.com`.

**Connecting a person to it.** Searching and charting need nothing. To send questions to Claude or
create investigations from the page, the person needs two things:

1. Their GitHub account added as a collaborator on this repository (the workflows ignore everyone else).
2. A fine-grained personal access token limited to this repository with "Issues: Read and write",
   pasted once into the page's Settings. It stays in that browser and is sent only to GitHub.

Questions and investigations created this way are public issues on a public repository.

Voice: the microphone uses the browser's own speech service (Chrome and Safari), which sends audio to
the browser vendor for transcription. Reading answers aloud is off by default.

## How investigations run

```
"Start an investigation" form ─► issue ─► workflow creates investigations/<slug>/investigation.yaml
                                                │
edit the file on GitHub and commit ─────────────┤
                                                ▼
                                   pipeline runs the seven stages
                                                │
                       results committed to investigations/<slug>/output/run.json
                                                │
                                   site rebuilt and deployed to Pages
```

| Trigger | What happens |
|---|---|
| An issue opened or edited with the form, by someone with access to the repository | the investigation file is created or its headline fields updated, then everything below |
| A push that changes an investigation file, the pipeline code or the corpus manifest | investigations whose inputs changed are re-run; the site is rebuilt |
| Manual run (Actions → investigations → Run workflow) | same, with an option to re-run everything |

An investigation is re-run only when something it depends on changed: its file, the reference
corpus, the pipeline version, or whether a model is available. Unchanged investigations cost nothing.

Issues from people without access to the repository are ignored by the workflow, so a stranger
cannot spend the model allowance or publish to the site.

## Turning on generated analysis (one-time, about two minutes)

Without this step the automation still works and publishes structured checks: coverage and gaps,
the evidence inventory, the verdict ceiling, national context charts and retrieved research.

Generated analysis uses a Claude subscription through the Claude Code tool, not an API key. GitHub
needs a token for that sign-in. One command creates it, checks it and stores it:

```bash
python3 scripts/setup_claude_token.py
```

Your browser opens; approve there and return to the terminal. The script reads the token from the
sign-in command, hides it on screen, confirms it works with one tiny request, and stores it as the
`CLAUDE_CODE_OAUTH_TOKEN` repository secret. There is nothing to copy or paste. If something goes
wrong it stores nothing and prints what happened with any token hidden.

(Doing it by hand with `claude setup-token` and `gh secret set` is unreliable: the terminal wraps the
token over two lines, and the paste prompt stops at the line break, storing an empty secret.
`scripts/store-claude-token.sh` stores a token you have already copied, if you need that.)

Then re-run everything once: Actions → investigations → Run workflow → tick "Re-run every investigation".

- The token acts as your Claude account. Keep it only in the repository secret. Revoke it from your
  Claude account settings if it is ever exposed.
- Usage counts against your Claude plan's limits. One investigation is seven model calls.
- If you later get an API key, set an `ANTHROPIC_API_KEY` secret instead and the workflow uses that.

To use the same sign-in on your own computer, run `claude` once and sign in with `/login`. The local
app then finds it by itself.

### How the model is confined

The Claude Code tool is an agent that can normally run commands and edit files. Here it is started
with every tool disabled, no MCP servers, no skills, no settings and no saved session, in an empty
directory, with only its token in the environment. It reads the prompt and returns structured text.
Uploaded and retrieved text is still untrusted input: the citation checks, the verdict ceiling and
the stage gates do not depend on the model behaving.

## The investigation file

`investigations/<slug>/investigation.yaml`. Edit it in the browser (the report page has an
"Add what you know" button) and commit.

```yaml
title: Low antenatal care attendance in Ward 4
place: {country: Nepal, province: Karnali, district: Humla, municipality: Simkot, community: Ward 4}
reported_concern: Few pregnant women attend antenatal care check-ups
reported_by: Municipal health section, from HMIS returns
target_population: Pregnant women and recent mothers
objectives: Decide whether outreach clinics are warranted

evidence:
  - id: register-2025                 # your own short name, used by `source:` below
    kind: primary_data                # primary_data | secondary_data | published_research | institutional_report |
                                      # policy_document | news | community_testimony | expert_opinion
    title: Health post ANC register, 2025
    geo_scope: community              # community | municipality | district | province | national | other_country | global | unknown
    published: "2025"
    author_org: Ward 4 health post
    excerpt: |
      Aggregate counts only. No names.
    limitations: Register completeness not assessed.
    checked_by: Initials, 2026-01-10  # add once a person has compared this with the original

facts:
  problem_validation:
    measured_evidence:
      - statement: The register shows fewer first visits than expected pregnancies.
        how_known: verified           # verified | historical | estimated | community_reported | missing
        as_of: "2025"
        source: register-2025
  contextual_analysis:
    history:
      - statement: Mothers' group programme
        how_known: historical
        organisation: Name of organisation
        period: 2017-2019
        outcomes: What was reported
        evaluation: What an evaluation found, if there was one

unavailable:                          # optional: a stage that genuinely cannot be done, with the reason
  needs_assessment: No field access this quarter.
```

Stages and the entries each accepts under `facts`:

| Stage | Entries |
|---|---|
| `community_profile` | `geography`, `demographics`, `socioeconomic`, `education`, `livelihoods`, `migration`, `health_access`, `health_infrastructure`, `culture`, `language`, `institutions`, `governance`, `environment`, `vulnerable_groups` |
| `problem_validation` | `what`, `identified_by`, `who_affected`, `how_widespread`, `frequency`, `severity`, `measured_evidence`, `systemic`, `trend`, `contradicting` |
| `needs_assessment` | `observed`, `expressed`, `felt`, `normative`, `comparative`, `barriers`, `community_priorities`, `institutional_priorities` |
| `contextual_analysis` | `history`, `sociocultural`, `behavioural`, `governance`, `economic`, `environmental`, `health_system`, `current_events`, `stakeholders` |
| `evidence_review` | `search_focus` |
| `intervention_curation` | `candidate`, `constraints`, `community_preferences` |
| `evaluation` | `baseline`, `data_systems`, `me_resources` |

What each entry means is described on the stage pages of the app and in `chi/pipeline/stages.py`.
A file that cannot be read produces an error page on the site that says what is wrong.

## Running the same thing locally

```bash
python -m chi.batch run
```

```bash
python -m chi.site build --out _site
```

## Keeping the automation healthy

The rule the workflows follow: **a run goes red only for a defect a person has to fix.** Anything that
passes by itself is retried, and anything that cannot be done now is deferred and picked up later.

| Workflow | When it runs | What it does | When something is in the way |
|---|---|---|---|
| `tests` | every push | runs the test suite, including checks on the workflow files themselves | a failing test is a real defect: the push shows a red mark |
| `investigations` | a change to an investigation, the pipeline or a manifest; the investigation form; on demand | runs the pipeline, commits results, deploys the site | runs wait in a queue, one at a time. If Claude cannot be reached, structured checks are published and the analysis is run again later |
| `ask` | a `question` issue from someone with repository access; on demand for one issue | retrieves, answers, comments, records the answer | if Claude cannot be reached the answer is given from the data alone, labelled `answer-pending`, and written again when Claude is back |
| `resolve gap` | started by `ask` when part of an answer was missing | plans a search, adds PubMed records (for the primary country and worldwide reviews) and matching WHO indicators, re-answers, closes the task | a source that is down: the task is labelled `search-pending` and searched again. Nothing at any source: `needs-human` |
| `harvest literature` | daily | continues unfinished literature harvests, commits, rebuilds the site | a source that is down is skipped with a warning; progress is saved after every year |
| `refresh reference data` | monthly | re-harvests indicator series for all six countries, commits them and rebuilds the site | a source or a series that fails keeps the copy on file |
| `watchdog` | twice an hour | runs a failed or cancelled run once more; answers `answer-pending` questions again; repeats `search-pending` searches; re-runs investigations whose analysis failed; rebuilds the site if it fell behind | never fails; what it cannot do now it tries on the next round |
| `self-check` | weekly, on demand, and early when answers stay owed | tests the Claude token, the site, every workflow's last run, the investigations and the harvests; tries the newest Claude tool and adopts it if it works | opens one issue, "Automation needs attention", and closes it when everything passes again |

What makes this hold:

- **Nothing is cancelled for waiting.** Every workflow that takes turns uses `queue: max`, so a run
  waits for the one ahead of it. (GitHub otherwise cancels a waiting run when another arrives.)
- **Pushes cannot collide.** Every workflow commits through `scripts/ci/push.sh`, which rebases onto
  whatever landed first and tries again. Literature files merge as a union, so two runs adding
  records to the same file both keep theirs.
- **Versions are pinned.** Python packages install from `constraints.txt` and the Claude tool from
  `.github/claude-code-version`. A new release cannot break a run by appearing. The weekly check
  moves the Claude tool forward only after the new version has answered with the real token.
- **Short blips are retried on the spot**: installs, calls to GitHub, a model call that timed out or
  met an overloaded service, the Pages deployment.
- **Longer outages are deferred, not failed.** The labels are the queue: `answer-pending` and
  `search-pending` are the watchdog's list; `needs-human` is a person's.
- **Files are written whole or not at all**, so a harvest stopped half-way leaves nothing broken.
- **Tests run before every push** from a clone that has run `git config core.hooksPath scripts/hooks`.

Open issues labelled `needs-human` are the automation's to-do list for people: things it looked for
and could not find at any source it can reach, usually because they need local measurement, local
records or asking the community. After three days of trying something by itself, the watchdog also
hands it over with this label.

Things that need a person, about once a year or when the "Automation needs attention" issue says so:

- **The Claude token expires after a year.** Run `python3 scripts/setup_claude_token.py` again.
- **Claude's usage limit.** Answers asked while the plan's limit is reached are given from the data
  and written properly once the limit resets. Nothing to do, but a very busy day means a wait.
- **GitHub pauses scheduled workflows after 60 days without repository activity.** Any commit, or
  pressing "Enable workflow" on the Actions page, resumes them.

## What the automation does not do

- It does not collect local data. Someone has to add what is known about the community.
- It does not record a qualified person's review. Review sign-off exists in the app, not yet in files.
- It has no private mode. Public repository, public site.
