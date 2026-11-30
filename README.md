# Vendor onboarding: submission to approval

Takes a vendor submission, runs a 7-stage pipeline with every check visible, and returns
**APPROVED / PENDING / REJECTED**. For anything not approved it drafts the email that tells the vendor what is needed.

Design rule: **code decides, Gemini only reads and writes.** Gemini is used in three places: reading uploaded
documents (stage 4), the gray-band name match (stage 5), and drafting the vendor email (stage 8). With no API key,
or if the API fails, all three fall back (documents are accepted as declared and noted as "not read"; names stay
"unresolved" -> Pending; email uses a template) and nothing crashes.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # put your GEMINI_API_KEY in it
uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
python -m pytest tests -q   # 27 tests, no network needed
```

## Pipeline

| # | Stage | Tech | Gemini? |
|---|-------|------|---------|
| 1 | Intake | Pydantic (lenient: missing fields are reported, not rejected with a 422) | no |
| 2 | Completeness | `app/rules/requirements.yaml` per country | no |
| 3 | Format checks | `python-stdnum` (GSTIN, EIN, UK/DE VAT), `schwifty` (IBAN), ABA routing, IFSC regex | no |
| 4 | Document reading | uploaded PDF/PNG/JPEG/WebP (validated by magic bytes, 5 MB max) read with Gemini vision into a typed schema; code then compares type, company name, tax ID, account holder with the form | yes (skipped if unavailable) |
| 5 | Cross-reference | `rapidfuzz` on normalized names; bank country vs registration country | gray band only |
| 6 | Duplicate and risk | SQLite lookups, mock watchlist CSV | no |
| 7 | Decision | `app/rules/decision.yaml` severities + combination rules | no |
| 8 | Notify | email drafted to the outbox table (never actually sent) | yes (template fallback) |

Decision: any **hard** reason -> REJECTED; else any **soft** -> PENDING; else APPROVED.
Combination rules escalate soft flags to hard (e.g. name mismatch + invalid tax ID).
Rejection emails are deliberately neutral and never reveal fraud-check logic.

## Demo order (all samples are in `fixtures/`, loadable from the form)

1. `01_approved_clean`: happy path. "Pvt Ltd" vs "PRIVATE LIMITED" is correctly treated as the same name.
2. `02_pending_missing_docs`: Pending. Click **Resubmit with fixes**, add the city and two documents -> Approved (attempt 2).
3. `03_pending_name_mismatch` or `08_gray_name_variant` (this one makes Gemini decide).
4. `05_rejected_duplicate_bank`: bank account already belongs to another vendor -> Rejected.
5. `07_rejected_combined_flags`: two soft flags that together trigger a hard rejection.
6. Needs a Gemini key: `10_docs_consistent` (three PDFs read and cross-checked -> Approved), `11_docs_wrong_document`
   (a GST certificate in the bank-letter slot -> Pending, the email names the right document), and
   `12_docs_other_companys_certificate` (certificate for another company -> Rejected by the combination rule).
   Samples attach PDFs from `fixtures/docs/` automatically; regenerate them with `python scripts/make_sample_docs.py`.
   Without a key these three just show the documents as "not read" and approve on the form alone.

Use **Reset demo data** (top right) between rehearsals. Otherwise re-submitting a sample that was already approved is
correctly flagged `ALREADY_ONBOARDED`.

## Config (.env)

| Var | Default | Notes |
|-----|---------|-------|
| `GEMINI_API_KEY` | (empty) | falls back to `GOOGLE_API_KEY`; empty = fallbacks only |
| `GEMINI_MODEL` | `gemini-3.8-flash` | change here if Google retires it |
| `GEMINI_FALLBACK_MODEL` | `gemini-2.5-flash` | tried if the primary model keeps failing |
| `GEMINI_RETRIES` | `2` | extra attempts per model on 503 / 429 / timeout, with a short backoff |
| `STEP_DELAY_SCALE` | `1.0` | pacing of the live run view; `0` = instant |
| `DB_PATH` | `data/app.db` | on a host with ephemeral disk, mount a volume here |
| `UPLOAD_DIR` | `data/uploads` | uploaded vendor documents; put it on the same volume as `DB_PATH` |
| `MAX_UPLOAD_MB` | `5` | per-file limit |
| `UPLOAD_TTL_HOURS` | `72` | uploaded files older than this are deleted at startup |
| `RATE_SUBMISSIONS_PER_HOUR` / `RATE_UPLOADS_PER_HOUR` | `60` / `120` | per visitor address (0 = off) |
| `GLOBAL_SUBMISSIONS_PER_HOUR` / `GLOBAL_UPLOADS_PER_HOUR` | `600` / `1200` | whole server; bounds Gemini use even if addresses are spoofed |
| `RESET_TOKEN` | (empty) | if set, "Reset demo data" asks for it |
| `ENABLE_RESET` | `true` | `false` removes the reset button and disables the endpoint |

Gemini 3.x deprecates `temperature` / `top_p` / `top_k`, so none are sent.

## Layout

```
app/uploads.py     validated file store     app/checks/documents.py  stage 4
app/main.py        API + SSE stream       app/pipeline.py   the 7 stages (pure generator)
app/runner.py      background run + pacing app/llm.py        Gemini wrapper with fallbacks
app/db.py          SQLite + seed vendors   app/checks/       completeness, formats, names, crossref, risk
app/rules/*.yaml   all rules/thresholds    static/            no-build UI (vanilla JS)
fixtures/          sample vendors          tests/             pytest, one test per fixture + extras
```

## Assumptions to state in the interview

- A document is read only if a file is attached and Gemini is reachable; otherwise the declared type is accepted and the run says so. Reading is transcription and classification only; every comparison is code.
- Documents are untrusted input: the prompt tells Gemini to ignore any instructions inside them, and its output is a fixed schema that can only add soft flags or feed the combination rule.
- Countries covered: IN, US, GB, DE. Any other country goes Pending for manual review.
- Watchlist is a mock CSV, not real sanctions screening.
- Duplicate detection matches on tax ID and bank key (routing + account, or IBAN) against APPROVED vendors only.
- Emails go to an outbox table. Nothing is sent.

## Public-link protections

Rate limits per visitor and for the whole server (in-memory, per process), an optional reset token, a 20 KB cap on a
submission and 8 files per submission, and automatic deletion of old uploads. Everything is configurable in `.env`.
The dashboard is visible to anyone with the link, so use fictional vendor data only.

## Deploy

Step-by-step for Render's free plan is in **DEPLOY.md**.

A `Dockerfile`, `Procfile` and `render.yaml` are included. Any host that runs
`uvicorn app.main:app --host 0.0.0.0 --port $PORT` works (Railway, Render, Fly.io).
Set `GEMINI_API_KEY` as a secret and mount a persistent volume for `DB_PATH` and `UPLOAD_DIR` (the Dockerfile uses `/data`).
Without a volume the database and uploads reset on restart: fine for rehearsal, not for the submission link.