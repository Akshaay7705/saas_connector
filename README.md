# Issue Connector Service

A small FastAPI service that syncs GitHub or GitLab issues into PostgreSQL. It uses Python 3.12, HTTPX, SQLAlchemy 2, Alembic, Pydantic, pytest, and respx. Docker Compose runs the API and PostgreSQL; no queue or worker service is required.

## Run it

1. Copy `.env.example` to `.env` and set the source credentials and repository/project. Only the source you plan to sync needs configuration.
2. Start the service:

   ```sh
   docker compose up --build
   ```

3. Check the service and start a sync:

   ```sh
   curl http://localhost:8000/health
   curl -X POST http://localhost:8000/syncs \
     -H 'Content-Type: application/json' \
     -d '{"source":"github"}'
   ```

4. Use the returned run ID with `GET /syncs/{id}` to monitor progress. Browse normalized records at `GET /records?source=github&limit=50&offset=0`.

GitHub needs a token with read access to repository issues. GitLab needs an access token that can read the configured project. For a self-managed GitLab, set `GITLAB_URL` to its base URL. The service takes its first API page from the configured repository/project and follows each API response's `Link` URL for later pages. Links are restricted to the provider's API host so an unexpected link cannot send an authorization header to another host.

## Run tests

With Docker Compose, the test service runs against a separate PostgreSQL database named `connector_test`:

```sh
docker compose --profile test run --rm tests
```

The PostgreSQL integration tests create and drop their tables in `TEST_DATABASE_URL`; point that variable only at a disposable test database. The rest of the tests use respx or HTTPX mock transports and do not call third-party services.

For local development without Compose, install the project and test dependencies, then set `TEST_DATABASE_URL` to a disposable PostgreSQL database:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e '.[test]'
pytest -q
```

## Architecture

- `app/connectors/` contains the common `Connector` protocol, provider HTTP clients, record mapping, pagination checks, and shared retry policy. A connector checks credentials, fetches pages since a timestamp, and maps each provider's issue to `CommonRecord`.
- `app/services/sync_engine.py` only calls that interface. It does not branch on GitHub or GitLab behavior. It writes pages transactionally and advances the timestamp cursor only after the complete fetch succeeds.
- `app/db/models.py` defines the records, cursors, and sync-run tables. Alembic manages schema changes.
- `app/api/routes.py` contains sync control, run status, record listing, and database health routes. FastAPI background tasks run sync work inside the API process.

## Data model and incremental behavior

`records` stores common fields plus each original response object in `raw_json`. Its unique key is `(source, resource, external_id)`, so reruns update the existing row instead of making duplicates. A cursor belongs to one configured provider resource. Each run captures its start time as the high-water mark and reads from the saved cursor minus a 60-second overlap. The overlap covers equal timestamp boundaries and changes that move while pages are being fetched; upserts make replay safe. A run commits each page but does not move the cursor if a later page fails. The next run replays those pages and can resume safely.

The database also has a partial unique index allowing only one `running` run per provider/resource. Runs found as `running` at startup are marked failed. This matches the single-service deployment in Compose.

## API

- `POST /syncs` with `{"source":"github"}` or `{"source":"gitlab"}` starts work and returns `202` with a run ID. It returns `409` if that provider/resource already has a running sync. Provider configuration comes from environment variables.
- `GET /syncs/{id}` returns status, fetched and written counts, error, and timestamps.
- `GET /records` accepts `source`, `limit` (1–100), and `offset` query parameters. Results sort by update time, newest first.
- `GET /health` runs `SELECT 1` against PostgreSQL and returns `503` if the database is unavailable.

## Decisions and limitations

- This is intentionally a single-process background-task design. Syncs are not durable jobs: a process crash interrupts a run, and startup marks it failed. The cursor remains unchanged, so a later manual sync can replay safely. For a larger deployment, move the work to a durable job system only when the extra infrastructure is justified.
- One GitHub repository and one GitLab project are configured per deployment. The schema keys cursors and records by resource so multiple resources can be added later.
- Retry behavior uses up to five attempts for timeouts, HTTP 5xx, 429, and rate-limit-related GitHub 403 responses. It honors `Retry-After` and supported reset headers, with exponential full jitter otherwise. Authentication failures and other 4xx responses fail immediately.
- Sync run counters count issue items fetched and upserted during that run. An upsert counts as written even when it replaces an existing row.
- Cursor overlap can cause extra requests and repeated upserts. The design favors safe replay and simplicity over tracking timestamp ties as a compound provider cursor.
- GitHub's repository issues endpoint includes pull requests; they are excluded before mapping. GitLab issue IDs and GitHub issue IDs are stored as strings so the common schema does not depend on provider-specific integer types.
- Logs are not configured to print request headers or bodies. Connector failures store safe status messages, and unexpected internal errors are reduced to a generic run error.

## Official API references

- [GitHub repository issues](https://docs.github.com/en/rest/issues/issues), [pagination](https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api), and [REST rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api).
- [GitLab issues](https://docs.gitlab.com/api/issues/), [REST pagination](https://docs.gitlab.com/api/rest/), and [GitLab.com rate limits](https://docs.gitlab.com/user/gitlab_com/rate_limits/).
