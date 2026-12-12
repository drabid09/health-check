# Security, privacy and responsible use

## Scope of use

This is population-level public health decision support. It is not a diagnostic tool and gives no
advice about individual patients. Every intervention output is decision support that requires review
by a qualified person and consultation with the community before anything is implemented.

## What leaves the machine

| Destination | What is sent | When |
|---|---|---|
| Model provider (Anthropic) | the investigation fields, recorded facts, evidence library content and earlier stage outputs for that investigation | only when a stage is run, or "Answer from sources" is used, with model credentials configured |
| World Bank, WHO, DHS, Europe PMC | country codes and indicator codes; no investigation data | only when the harvester is run |

Nothing else is transmitted. With `CHI_LLM_PROVIDER=none` no investigation data leaves the machine.

## Running on GitHub is public

The GitHub automation commits investigation files and results to this repository and publishes them
on GitHub Pages. With a public repository, all of it is readable by anyone. Use it only for
population-level, non-identifying information, or make the repository private. The workflow ignores
issues from people without access to the repository, and the model runs with all tools disabled
(`docs/AUTOMATION.md`).

## Personal data

- **Do not enter identifiable individuals.** The forms say so, and the data model has no field for them.
- **Identifier screen.** Before any text is sent to the model, emails, phone numbers and long
  identifier-like numbers are replaced with placeholders (`CHI_LLM_REDACT_IDENTIFIERS`, on by
  default). This is a screen for accidents, not anonymisation: names, addresses and rare
  combinations of attributes pass through. Remove them before upload.
- Do not send identifiable patient information to an external model provider without a legal basis,
  a data processing agreement and an explicit decision to do so. The default configuration assumes
  none of that is in place.

## Prompt injection

Uploaded documents, evidence excerpts and corpus abstracts are third-party text. They are wrapped
in `<evidence>` tags and the system prompt instructs the model to treat tagged content as data and
to report any instructions found in it. This reduces the risk and does not eliminate it. The
structural defences are independent of the model: generated output cannot add citations that do not
exist, cannot raise a validation verdict above what the evidence classes permit, and cannot unlock a
gated stage.

## Access control

- By default the server binds to `127.0.0.1` and has no login.
- Set `CHI_ACCESS_TOKEN` to require HTTP Basic authentication on every route except `/api/health`.
  Use it whenever the app is reachable from another machine, and serve it behind TLS.
- There are no user accounts or roles yet. Everyone with the token can read and change everything.

## Not yet implemented

These are required before use with sensitive data or on a shared server, and are tracked in
`docs/ROADMAP.md`: role-based access control and per-user audit identity; CSRF protection on forms;
encryption at rest (use an encrypted volume or managed database until then); consent records; data
retention and deletion policies; rate limiting; malware scanning of uploads.

## Secrets

No secret is stored in the repository. Configuration is read from the environment or an untracked
`.env` file; `.env.example` lists every variable. Model credentials come from `ANTHROPIC_API_KEY` or
an `ant auth login` profile.

## Bias and discrimination

The system prompt forbids inferring beliefs or behaviour from ethnicity, religion, caste, gender,
geography or income, and frames cultural statements as hypotheses to validate with the community.
A prompt is not a guarantee. Reviewers should read generated sociocultural content with that in mind
and reject anything that stereotypes.

## Reporting a vulnerability

Open a private security advisory on the GitHub repository rather than a public issue.
