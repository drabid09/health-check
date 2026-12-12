# Contributing

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Python 3.9 or later. Tests use a synthetic fixture corpus under `tests/fixtures/` and never call an
external service.

## Ground rules

- **Never commit invented data.** Everything under `data/reference/` must come from the harvester.
  Test fixtures must be labelled synthetic in their own text.
- **Never weaken a safeguard without a test that shows why.** The gates, the verdict ceiling and
  evidence verification each have tests; change them together.
- **New analytical claims go through `Finding`.** If generated output can state something, it must
  be able to say what it rests on, and `verify()` must be able to check it.
- **No secrets in code or history.** Add new settings to `.env.example` and `chi/config.py`.
- Keep `README.md` and `docs/` in step with behaviour, including known limitations.

## Adding a country

```bash
python -m chi.reference.harvest --iso3 KEN --dhs KE --name Kenya
```

Then set `CHI_COUNTRY=KEN`. Review the manifest's `requested_but_unavailable` lists.

## Adding a model provider

Subclass `Provider` in `chi/llm/provider.py`, implement `available`, `describe` and `generate`
(returning a dict validated against the given Pydantic schema), and register it in `get_provider`.
