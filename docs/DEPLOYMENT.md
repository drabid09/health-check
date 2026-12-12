# Deployment

## What "hosted on GitHub" covers

GitHub holds the source code, the version-controlled reference corpus, the test workflow and the
scheduled corpus refresh. The application itself is a Python web server with a database, so it
cannot be served from GitHub Pages, which only serves static files. Run it locally or on a server.

## Local

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m chi
```

Serves http://127.0.0.1:8000. State lives in `var/` (SQLite database and the derived search index).
Deleting `var/reference_index.sqlite` forces a rebuild of the index from `data/reference/`.

## Docker

The Dockerfile has not been built or tested yet.

```bash
docker build -t community-health-intelligence .
```

```bash
docker run -p 8000:8000 -v chi-data:/app/var -e CHI_ACCESS_TOKEN=change-me -e ANTHROPIC_API_KEY=... community-health-intelligence
```

## On a server

1. Set `CHI_ACCESS_TOKEN`. Without it anyone who can reach the port can read and change everything.
2. Put the app behind a reverse proxy that terminates TLS (Caddy, nginx). Do not expose port 8000 directly.
3. For more than one user at a time, use PostgreSQL: install a driver and set
   `CHI_DATABASE_URL=postgresql+psycopg://user:password@host/dbname`.
4. Keep `var/` (or the database) on an encrypted volume and back it up.
5. Provide model credentials through the environment or the platform's secret store, never in the image.
6. Read `docs/SECURITY_AND_PRIVACY.md` before entering any real investigation data.

## Health check

`GET /api/health` returns status, whether a model is configured and the corpus size. It is the one
route that does not require the access token.
