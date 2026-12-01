# ResQNet local MVP runbook

## Start the application

From `<owner-private-local-path>`, activate the existing virtual environment and start the API:

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, from `<owner-private-local-path>`, run:

```powershell
..\.venv\Scripts\python.exe -m streamlit run app.py
```

Streamlit uses `RESQNET_API_URL` if set, otherwise `http://127.0.0.1:8000`.
The configured database in `.env` is the application's database; use the dedicated
`resqnet_test_db` for tests and verify `SELECT current_database()` before test writes.
Do not print or commit credentials.

## Checkpoint setup

The Supervisor approval workflow requires the LangGraph PostgreSQL checkpoint
tables. If they have not been provisioned in the intended application database,
the following explicit command checks the configured and connected database names
before initializing them:

```powershell
python -m app.ai.workflows.setup_checkpoints --database DATABASE_NAME
```

Replace `DATABASE_NAME` with the exact intended database name. This setup was verified on a fresh isolated test database, where all four
checkpoint tables were created. A separate synthetic test also verified a paused
workflow could resume after FastAPI restarted.

## Documents and NVIDIA

Staff can upload PDF/DOCX files in **Documents and RAG**, process them, then search
or ask a question. NVIDIA requires a configured `NVIDIA_API_KEY`; chat model is
controlled by `NVIDIA_CHAT_MODEL`. Embeddings default to
`nvidia/nemotron-3.5-embed-1b` and may be configured with
`NVIDIA_EMBEDDING_MODEL`; the model must return 2048-dimensional vectors.

Search uses only chunks tagged with the active embedding model. Existing chunks
are retained, but documents indexed before model tagging or with another model must
be processed again before they appear in search. Processing replaces that document's
chunks only after its new embeddings have been generated successfully.

## Email and approval limitations

Email delivery is manual: an administrator can dispatch or retry pending/failed
request-related emails from the Human Approvals email queue. SMTP submission is not
proof of inbox delivery. A crash after SMTP acceptance and before the database
status commit can result in a duplicate on retry. There is no automatic retry worker.

Approval expiry is an explicit staff action. Reviewer reassignment and automatic
expiry are not implemented. A synthetic proposal survived a FastAPI restart and resumed; one concurrent
approve/reject race produced one success and one conflict. This is not a stress test.

## Verification

```powershell
python -m compileall -q app frontend tests
python -m pytest -q
```

The existing checkpoint tests persist isolated checkpoint records in the test
database; the newer API integration tests use rollback-only transactions. Live
NVIDIA tests send synthetic, non-sensitive content to the provider and are not
part of the normal automated suite. Never run live SMTP in automated tests.


## Verified local functionality

An earlier full automated suite reported 168 passed, 0 failed and 0 skipped;
compilation passed. An authenticated synthetic browser journey covered citizen
request, Supervisor proposal, approval and rejection, allocation completion,
administrator organization actions, document upload and retrieval. Live NVIDIA
RAG and synthetic-document reindexing passed. A paused workflow resumed after
FastAPI restarted, and one concurrent approve/reject race produced one decision.
The administrator email queue was exercised through the browser with a simulated
mail sender, including failure and retry; live SMTP delivery remains unverified.
These are targeted checks, not a production load test or accessibility audit.

## Manual browser checklist

Use synthetic accounts and records against a verified isolated test database;
check `SELECT current_database()` before any test writes and never use
`resqnet_db` for test data. Use mocked SMTP; do not send real email. Start
Streamlit from `frontend` so the configured light theme is loaded.

For every page below, use the mouse and keyboard to check normal, hover, selected,
focus, disabled and error states where available. Check readable text in the
sidebar, tabs, buttons, dropdown options, forms, messages and tables. Confirm
focus has a visible outline and hover does not obscure text.

- **Login and Citizen:** Check login, registration and validation messages; open
  the dashboard, profile, notifications, Relief Requests, Shelters and Disaster
  Relief Map. Check request submission and tracking using synthetic data.
- **Coordinator:** Check the command center, Disaster Relief Map, Relief Requests,
  Shelters, Volunteers, Resources, AI Supervisor, Human Approvals, Allocation
  Tracking and Documents and RAG. Inspect dropdowns, selected tabs and a
  synthetic proposal and decision.
- **Admin:** Check Admin Management tabs, controls and role-appropriate navigation;
  open Human Approvals > Email Queue and verify send/retry only with mocked SMTP.
- **Volunteer:** Check the volunteer dashboard, profile, availability and
  Volunteer Management; verify that restricted staff pages show their access guard.
- **Shelter manager:** Check the role dashboard and Shelter Management, including
  controls for a synthetic assigned shelter and access guards on staff pages.
- **Organization:** Check the role dashboard and available navigation; verify
  restricted pages show an access guard.

Record any unreadable control with its role, page, state and a screenshot. The
configured theme is light; dark mode is not verified. Do not claim WCAG compliance
without a separate accessibility audit. Full page-by-page interaction verification
remains open until these manual checks are completed.


## Account onboarding and administrator setup

The public login screen provides **Create a Citizen Account**, **Become a
Volunteer**, and **Register Organization / NGO**. Volunteer and organization
applications start PENDING. Applicants can sign in to see their status; only an
administrator can verify them. Volunteer allocation and volunteer vehicle
registration require a verified volunteer profile. Organization accounts must
be associated with a verified organization to create additional organization
records. Existing organization accounts created before applicant associations
do not automatically acquire an association; an authorized migration/review is
needed for those accounts.

An administrator signs in through the ordinary login form and can open
**Administration** from role-filtered navigation. An existing administrator
assigns ADMIN, RELIEF_COORDINATOR, or SHELTER_MANAGER roles in Administration >
Users. These privileged roles cannot be selected through public registration.

For a new local database with no administrator, run the explicit bootstrap only
after confirming the configured database is the intended target:

```powershell
python -m app.core.bootstrap_admin --database DATABASE_NAME --name "Full Name" --email ADMIN_EMAIL --phone PHONE
```

The command checks the configured and connected database names, refuses to run
if an administrator already exists, and prompts twice for the password without
putting it in the command or source code. It has not been run as part of the
onboarding verification. There is no default password.

The new organization-applicant association requires Alembic revision
`f42a1bc23456`. Verify the target database and current revision before applying
`python -m alembic upgrade head` to the intended application database. The new table was provisioned in `resqnet_test_db` for tests. The application
database migration was subsequently applied with explicit authorization as recorded below.


## Onboarding acceptance follow-up

Before migration, the configured application database was verified read-only as
`resqnet_db` at revision `d123d22b32f2`; `organization_applicants` was absent.
The incremental migration succeeded in a fresh isolated database and preserved a
synthetic pre-existing organization. It was subsequently applied to `resqnet_db`
with explicit authorization, as recorded below.
Legacy organization accounts do not acquire links automatically, and no secure
legacy-linking workflow is implemented.

A rollback-only browser test verified NGO registration, PENDING status, admin
verification, and the applicant seeing VERIFIED. The direct Administration link
was visible to the authenticated admin. Automated navigation tests cover all six
roles; the complete role/browser matrix remains a separate manual check. The
latest full suite reported 180 passed, 0 failed and 0 skipped; compilation passed.

For test-database password recovery, `python -m app.core.reset_test_admin_password --admin-id ID` prompts privately and refuses any database except
`resqnet_test_db`. Application-database credential changes need explicit account
selection and authorization; never put a password in a command, source file or chat.


## Authorized application migration

On 2026-12-01, `resqnet_db` was upgraded from `d123d22b32f2` to
`f42a1bc23456` after a custom-format backup was restored and checked in the
isolated database `<private-backup-id>`. The backup is at
`<owner-private-local-path>`.
All 18 pre-existing table row counts and complete user and organization records
matched before and after migration. The restored verification copy used
`--no-owner --no-acl`; ownership and privileges were not tested by that restore.


## Repository readiness

After the repository cleanup, the full suite passed 180 tests and compilation
passed. The PDF and RAG tests use the synthetic fixture
`tests/fixtures/synthetic_relief_policy.pdf`; the ignored original `tests/sample.pdf`
is retained locally and is no longer required by these tests. The frontend, new
migration, documentation and fixture were still untracked at the last audit: review
and add the intended files before creating a commit. No files were staged during
the audit. Database exports, `.env`, virtual environments, uploads, caches and
nested Streamlit secrets are ignored. The `*.sql` ignore rule also hides ordinary
SQL scripts, which must be explicitly unignored if they should be versioned.

The initial Alembic revision assumes an existing schema. A fresh-database bootstrap
has not been verified; do not treat migration-only setup as complete. The manual
role and UI interaction checklist above remains open.
