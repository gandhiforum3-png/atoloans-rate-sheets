# atoloans-rate-sheets

Rate sheet pipeline for ATOLoan: parses a lender's rate sheet PDF with Claude into a
structured `CreditUnionRateSheet`, and ingests it into the shared atoloan PostgreSQL
database (`bank_info`, `rate_policy_items`, `loan_program_items`).

Split out of `atoloan-backend`, which keeps `/ratesheetuploader` and `/update` as
pass-throughs to this service, so existing callers (dealer-hub-backend) are unchanged.

```
dealer-hub-backend ──► atoloan-backend /ratesheetuploader ──► POST /rate-sheets/parse  ──► Claude
                                       /update            ──► POST /rate-sheets/ingest ──► Postgres
                       (or directly)                          POST /rate-sheets/pipeline (both)
```

## Endpoints

Every `/rate-sheets` route takes a service token (`Authorization: Bearer`): a 5-minute access
token that Hydra issued to atoloan-backend (client `atoloan-api`, client credentials) for the
audience `atoloans-rate-sheets`, checked with atoloans-auth-client against `AUTH_ISSUER`'s keys.
`/parse` needs scope `ratesheets:parse`, `/ingest` needs `ratesheets:ingest`, `/pipeline` both.
A person's token never passes. Without `AUTH_ISSUER` every route answers 503.

| Method | Path | Body | Returns |
|---|---|---|---|
| `POST` | `/rate-sheets/parse` | multipart form, one or more PDF files | `{"status", "fields", "files": [{"filename", "parse_error", "rate_sheet"}]}` — nothing saved |
| `POST` | `/rate-sheets/ingest` | rate sheet JSON | `{"status", "bank_id", "rate_policy_items_count", "loan_program_items_count"}` |
| `POST` | `/rate-sheets/pipeline` | multipart form, one PDF as `file` | the ingest result plus `filename`, `rate_sheet`, `name_inferred_from_filename` |
| `GET` | `/health` | — | `{"status": "ok"}` (no token) |
| `GET` | `/health/db` | — | `{"status": "ok"}` or 503 (no token) |

Errors: 401 bad/missing token · 403 another caller or scope · 413 file over 20 MB · 415 not a PDF / not a form ·
422 unparseable PDF or invalid rate sheet (with a user-safe `detail`) · 500 database failure.

Ingest upserts by credit union name. A lender inserted for the first time gets
`approval_status = 'pending'` (the column default) and is not offered to customers until
an admin approves it in atoloan-backend.

```bash
# a token for atoloan-backend's client, from a local Hydra (atoloans-auth's docker compose)
TOKEN=$(curl -s -u "atoloan-api:$ATOLOAN_API_CLIENT_SECRET" -d grant_type=client_credentials \
  -d audience=atoloans-rate-sheets -d "scope=ratesheets:parse ratesheets:ingest" \
  http://localhost:4444/oauth2/token | jq -r .access_token)
curl -H "Authorization: Bearer $TOKEN" -F "file=@SF FIRE CU.pdf" http://localhost:8002/rate-sheets/pipeline
```

## How parsing works

`app/services/parser.py` sends the PDF to Claude as a document block. The
`CreditUnionRateSheet` schema (`app/models/rate_sheet.py`) has well over 100 optional
fields, which is far past structured outputs' grammar limits, so it is given to Claude as a
regular (non-strict) `record_rate_sheet` tool and the tool input is validated with Pydantic:

- Drifted shapes are repaired without a retry (the whole sheet wrapped under one key or
  sent as a JSON string, or a section sent as a JSON string).
- A result that still fails validation, or has no loan programs with rates, gets one
  correction round: the problem goes back to Claude as a tool error in the same
  conversation (the PDF is prompt-cached). A second failure is reported as `parse_error`.
- Refusals use the server-side fallback; refusals and `max_tokens` truncation are reported
  as parse errors.

A typical rate sheet takes about a minute.

## Database

The tables are owned and migrated by **atoloan-backend** (`scripts/run_migrations.py`).
This service only reads and writes rows; run atoloan-backend's migrations first.

## Local development

```bash
# atoloans-auth-client comes from the private atoloan-auth repo: your git needs read access to it
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # fill in PG*, ANTHROPIC_API_KEY, AUTH_ISSUER
.venv/bin/uvicorn app.main:app --reload --port 8002
```

Ports: dealer-hub-backend 8000, atoloan-backend 8001, this service 8002. atoloan-backend
finds it through `RATE_SHEET_SERVICE_URL` (default `http://localhost:8002`).

## Tests

```bash
.venv/bin/python -m pytest -q --ignore=tests/integration   # unit: Claude and DB stubbed (what CI runs)
.venv/bin/python -m pytest -q                              # + integration: needs Postgres with the schema
RATE_SHEET_SAMPLE_PDF="/path/to/rate sheet.pdf" .venv/bin/python -m pytest tests/integration/test_parser_live.py   # live Claude call
```

The integration ingest test writes a uniquely named test lender and deletes it afterwards.
Real lender PDFs are kept out of git (`*.pdf` is ignored).

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PGHOST` / `PGPORT` / `PGUSER` / `PGPASSWORD` / `PGDATABASE` | localhost / 5432 / OS user / — / atoloan | shared atoloan database |
| `DATABASE_URL` | — | overrides the `PG*` variables |
| `ANTHROPIC_API_KEY` | — | required for parsing |
| `AUTH_ISSUER` | — | Hydra's issuer (https://auth.atoloans.com); service tokens are checked against its keys. Unset = every route 503 |
| `AUTH_JWKS_URL` | — | only where the issuer URL isn't reachable from here (local docker) |
| `MAX_RATE_SHEET_BYTES` | 20971520 | per-file upload limit |
| `ENABLE_DOCS` | false | expose `/docs` |
