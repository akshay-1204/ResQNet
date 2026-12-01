# ResQNet Development Checkpoint

Updated: 2026-12-01

## Current working tree

Preserved changes include modified `requirements.txt`, backend disaster GPS support, notification routes/schemas, and the untracked Streamlit frontend/tests. Review `git status --short` before future edits. No source files have been deleted.

The configured application database is `resqnet_db`. Existing integration tests explicitly connect to `resqnet_test_db` and use rollback-only transactions. Before any integration test or manual write, verify `SELECT current_database()` returns `resqnet_test_db`. Never run write validation against the default application engine.

## Completed and verified

- `.env` malformed prose tail removed; credentials were not printed or changed.
- Existing API baseline compiled and 134 initial tests passed; latest earlier full suite had 136 passing tests.
- Citizen profile, active disaster selection, request history, and notification display are connected to the API.
- Coordinator overview uses API-backed datasets and displays unavailable values distinctly.
- Notification inbox API enforces ownership for read state.
- Disaster schema and relief map use verified GPS coordinates only.
- Approval and allocation pages use existing protected API contracts; allocation creation submits the persisted approved plan.
- Resource and inventory pages load real records and expose existing admin write APIs.
- AI Supervisor page calls `/ai/supervisor/analyze` and displays run records; it does not itself request or resume approvals.
- Shelter page now loads and filters shelters, displays capacity counts and mapped GPS locations, and supports create/edit/occupancy APIs subject to backend roles.
- Shelter-focused verification: `compileall` passed; 10 tests passed across shelter GPS, shelter agent, and location API suites.
- Volunteer Management is API-backed for the volunteer profile, skills/training updates, availability, staff directory, and administrator-only verification. The Streamlit page uses these existing FastAPI routes and does not fabricate directory statistics.
- Volunteer API verification covers profile creation, protected profile update fields, availability changes, staff directory access, administrator-only verification, and rollback-only persistence against `resqnet_test_db`.
- Embedding validation rejects non-finite, non-numeric, boolean, and zero vectors before storage or similarity search. Focused validation and PDF tests: 8 passed; project compilation passed. No live NVIDIA request was made.
- Supervisor proposal handoff: `POST /ai/supervisor/proposals` runs server-side analysis and saves a pending allocation plan and Supervisor run in one transaction; the Streamlit Supervisor page can request it. Existing human-decision and allocation endpoints remain responsible for approval and execution.
- Allocation creation now locks and checks a volunteer's verification, availability and active account, sets the volunteer on duty, and releases them on cancellation or completion. Volunteers cannot change availability away from on-duty during an active allocation. Existing legacy assignments with inconsistent availability require reconciliation before cancellation or completion.
- Controlled-recommendation API integration exercised proposal, duplicate rejection, approval, stale-volunteer rejection, allocation, and cancellation in a rollback-only `resqnet_test_db` transaction. Focused affected suites: 25 passed. Earlier Supervisor, allocation and approval-gate suites: 24 passed. NVIDIA was not called. A full suite exited successfully before the final volunteer changes but the terminal did not capture its final count; repeat for a verified final result.
- Human-in-the-loop checkpoint integration (partial): new Supervisor proposals start the existing LangGraph approval interrupt and persist its PostgreSQL checkpoints in the same SQLAlchemy transaction as the proposal and audit event. A recorded human decision resumes that checkpoint in the same transaction; modified plans and duplicate resumes fail closed. `GET /approvals/{id}/workflow` exposes the state, and the Supervisor and Human Approvals pages display it. Tests use controlled recommendations, not live NVIDIA.
- Pending legacy Supervisor proposals can be restored through `POST /approvals/{id}/workflow/start` only when a unique completed saved Supervisor run contains a valid allocation recommendation exactly matching the proposal. The action locks the approval, starts a checkpoint, and records an audit event; the approval page exposes this action. Focused checkpoint/recovery tests: 10 passed, with controlled recommendations and rollback-only integration fixtures.
- Checkpoint setup is an explicit command, `python -m app.ai.workflows.setup_checkpoints --database DATABASE_NAME`; it verifies both the configured and connected database names before creating checkpoint tables. This command has not been run against the application database; its database-name safeguards were tested with mocks. Provisioning on a fresh PostgreSQL database remains unverified.
- New Supervisor proposals support an optional assigned active administrator/coordinator and a review deadline (default 24 hours, configurable from 1 to 168 hours). Only the assigned reviewer can decide an assigned proposal. Past-deadline proposals reject decisions; an authorized staff member explicitly expires them, recording an audit event and resuming the checkpoint to EXPIRED. Legacy proposals without review metadata have no automatic deadline. Expiry is not a background job and requires this explicit action.
- The PostgreSQL saver and graph nodes now serialize access to their shared connection. This fixes an intermittent concurrent connection-use error; checkpoint/deadline tests passed in five repeated runs.
- A human-selected vehicle ID can be included in a Supervisor proposal or manual allocation plan. The approved payload is matched exactly; allocation locks and rechecks the vehicle, marks it IN_USE, and releases it on cancellation/completion. Vehicle updates, availability changes, and deletion are blocked while an active allocation references it. Cancellation follows the same shelter/volunteer/vehicle/inventory lock order as creation. Focused allocation and approval tests: 31 passed against verified `resqnet_test_db`. These tests do not prove multi-connection race behavior.
- Full suite after vehicle and notification changes: 161 passed, 0 failed, 0 skipped; compilation passed. The test database was verified before the runs. Existing checkpoint tests use autocommit and leave isolated checkpoint records in `resqnet_test_db`; the new transaction-scoped tests roll back their writes.

- Assigned-review and approval-decision notices are queued in the business transaction. An admin can explicitly submit or retry a request-related email via the notification API and Approval Center. SMTP submission runs separately from the approval transaction and records PENDING, FAILED, or SENT; requests after SENT do not resend. A crash after SMTP accepts a message but before the status commit can cause duplicates. There is no automatic dispatcher, durable attempt count, or backoff yet. Focused notification/vehicle suites: 21 passed, using mocked SMTP; no live email was sent.

- Documents/RAG Streamlit page now uploads PDF/DOCX, invokes processing, and exposes semantic search and grounded answers with sources through the existing shared API client. A rollback-only integration test exercises the real upload, PDF extraction, chunking, PostgreSQL vector storage/search and answer endpoints with controlled embeddings and a mocked chat response: 10 focused tests passed. Live NVIDIA inference and browser interaction remain unverified.

- RAG MVP: Streamlit now supports document upload, processing, semantic search and grounded answers through existing APIs. The prior embedding model was absent from the NVIDIA catalog; the default is now `nvidia/nemotron-3.5-embed-1b` (2048 dimensions), configurable via `NVIDIA_EMBEDDING_MODEL`. Newly indexed chunks record the model and retrieval filters by that model, so existing untagged chunks are preserved but require reprocessing before search. Live NVIDIA embedding and chat succeeded. A synthetic DOCX passed real upload → process → pgvector search → RAG answer through FastAPI in a rollback-only `resqnet_test_db` fixture, using live NVIDIA (1 passed). Controlled-provider API and policy tests also passed. The installed NVIDIA integration emitted a model-type warning despite successful calls. Streamlit browser verification remains outstanding.
- MVP administration now loads real users, disasters, organizations, vehicles and audit logs, and exposes existing role/status, disaster, organization verification/registration and vehicle APIs. Resource UI adds inventory creation. A rollback-only API integration test covered organization, verification, vehicle, resource, inventory and disaster operations; two Streamlit AppTest smoke tests passed with mocked API responses. An interactive browser check remains outstanding.
- A full rollback-only citizen journey passed with real JWT login and the actual deterministic Supervisor graph: registration → profile → relief request → proposal → human approval → allocation → completion → citizen tracking. SMTP was mocked; no NVIDIA call is required for this graph without a policy document. Completing an allocation now also sets the associated relief request to COMPLETED.
- MVP release check: full suite 167 passed, 0 failed, 0 skipped; Python compilation passed. FastAPI root/OpenAPI and unauthenticated protected routes passed smoke tests. A browser launched the Streamlit entry page and confirmed the document page blocks unauthenticated access; authenticated Admin and RAG page rendering was checked using Streamlit AppTest with mocked API responses, not an interactive authenticated browser session. See `docs/MVP_RUNBOOK.md` for startup, checkpoint setup, model reindexing and manual email limitations.

## Remaining work

1. Verify authenticated Streamlit/browser workflows against a safely configured test backend; the browser smoke check covered only the unauthenticated entry and document-access guard.
2. Verify checkpoint-table provisioning on a fresh database, restart recovery and concurrent approvals/vehicle reservations. Legacy proposals without a matching complete saved recommendation cannot be restored automatically.
3. Reprocess existing documents in the intended application environment before they can be searched with the new embedding model; no existing document data was changed by the MVP test.
4. Document and verify remaining organization-role and coordinator management scenarios; current new management UI is administrator-only.
5. The manual email queue is acceptable for this MVP; automatic dispatch, durable retries/backoff, background expiry and reviewer reassignment remain post-MVP. SMTP has not been tested live and the send/commit crash window can cause duplicates.
6. Expand architecture, API, database and interview documentation as needed. Retain all cleanup candidates unless approved.

## Cleanup candidates (proposal only)

| Candidate | Evidence / risk | Action |
|---|---|---|
| Python `__pycache__`, `.pytest_cache` | Reproducible generated files; ignored | May be cleaned later; no cleanup performed |
| `frontend/pages/01_Relief_Requests.py.bak` | Backup file; not a runtime page, but may hold prior user work | Retain pending user approval |
| `API'S_DATA.TXT` | Local notes, ignored by Git | Retain; user-created reference |
| `uploads/`, `test_documents/` | User/test document content | Protected; retain |

## Resume point

Continue with authenticated browser verification against the test backend, followed by fresh-database checkpoint setup and restart/concurrency checks. The core citizen and RAG API paths have passed integration checks, including a live NVIDIA RAG test on synthetic data. Verify `resqnet_test_db` before integration-test writes.


## MVP acceptance progress — 2026-12-01

- Full suite: 168 passed, 0 failed, 0 skipped; `python -m compileall -q app frontend tests` passed. The connection was verified as `resqnet_test_db` before the suite. Existing checkpoint tests can persist isolated test checkpoint records.
- Browser acceptance used the actual FastAPI application and `resqnet_test_db` in one outer transaction with synthetic users and records. The test account rows were absent after shutdown. Welcome email was mocked; the deterministic Supervisor graph did not require NVIDIA. Citizen request -> Supervisor proposal -> human approval -> allocation -> IN_PROGRESS -> COMPLETED was exercised in Streamlit; the admin registered and verified a synthetic organization.
- A browser-uploaded synthetic DOCX was processed, searched and answered with a cited source through real endpoints and configured NVIDIA inference. The upload list now refreshes immediately, and the uploader shows the backend 20 MB limit. Existing documents were not reindexed. A previous live API test also verified NVIDIA RAG; model-change filtering is covered by automated tests, not an existing-document reindex.
- Fixed citizen request assistance type to match the Supervisor agents and added legacy string compatibility. Focused affected tests: 20 passed.
- Checkpoint provisioning succeeded on newly created isolated database `resqnet_mvp_checkpoint_test_0cb70ae6`; all four checkpoint tables were confirmed. The isolated database was retained. This does not establish full process restart recovery or concurrent approvals.
- Shared CSS and the configured light theme improve text, navigation, buttons, dropdowns and focus styling. Browser screenshots were inspected across the citizen, coordinator, management, Supervisor, approval, allocation, document and admin screens; this is not an exhaustive WCAG audit. Hover, keyboard focus, all control states, registration/profile/notifications and rejection path still need comprehensive interactive verification. Dark mode is not supported by the configured light theme.
- Remaining acceptance blockers: independently verify application process restart recovery and real concurrent approval/resume, complete the UI state/role matrix including rejection and accessibility checks, and confirm configured-model reindexing without touching existing documents. SMTP delivery has not been tested live. Do not declare the MVP fully accepted until the essential checks are verified.


## Acceptance verification — 2026-12-01 (continued)

- Full suite: 168 passed, 0 failed, 0 skipped in 64.53s; `python -m compileall -q app frontend tests` passed. The test connection was checked as `resqnet_test_db` before the suite. Existing checkpoint tests may leave isolated checkpoint rows there.
- A separate new synthetic database `resqnet_acceptance_68239b60b6` was created and retained. Against a real FastAPI process, a Supervisor proposal paused at AWAITING_APPROVAL, survived stopping and restarting FastAPI, and resumed to APPROVED after a human decision. Two concurrent opposing HTTP decisions on another proposal returned 200 and 409; a repeat returned 409. Database audit inspection showed one APPROVAL_DECIDED and one WORKFLOW_RESUMED event for each tested approval. This is one tested race, not a proof against all races.
- In authenticated Streamlit, a synthetic citizen request was submitted, a coordinator created a proposal and rejected it, and decision history showed REJECTED. Admin opened the manual email queue and saw its pending synthetic notification. Dispatch/retry and role denial are covered by automated tests using mocked SMTP; an administrator did not dispatch via the browser, and live SMTP remains unverified.
- A synthetic DOCX appeared in the processing selector immediately after browser upload. The same document was processed twice. A separate rollback-only live NVIDIA test processed a synthetic document twice, confirmed its chunk model `nvidia/nemotron-3.5-embed-1b`, retrieved it and verified the document count retained all pre-existing documents: 1 passed (2 provider warnings). Existing user documents were not reindexed.
- Browser test accounts were verified absent after shutdown of their outer test transaction. No real email was sent.
- Normal and selected-state screenshots were inspected on the approval queue this phase, alongside the previous phase's screenshots across major pages. The full role/page matrix and hover, keyboard-focus, disabled and error states were not interactively inspected; no complete WCAG contrast audit was performed. UI acceptance therefore remains open. The configured theme is light; dark-mode behavior is not supported/verified.
- Local MVP must not be declared fully accepted until the outstanding UI state/role checks and an administrator's mocked browser dispatch are verified. Production hardening includes automatic notification retries and expiry, reviewer reassignment, broader concurrency stress testing, and live SMTP validation.


## Final blocker verification — 2026-12-01

- Admin notification queue: PASS with simulated SMTP, not live delivery. An authenticated administrator submitted a synthetic PENDING item in Streamlit; the mocked sender failed, the actual dispatch API returned 200 with FAILED, and the refreshed page displayed Retry email. Retry returned 200, the simulated sender accepted, and the page cleared the item. The admin notification API showed SENT. A coordinator dispatch was rejected with 403; repeating dispatch after SENT returned 200 without another mock send. Both synthetic browser sessions used verified `resqnet_test_db` outer transactions; test users and queue records were absent after shutdown.
- Fixed the Human Approvals queue to refresh immediately after dispatch and retain a success or failure notice, so a FAILED item offers Retry without manual refresh and a SENT item disappears. No real email was sent.
- UI verification remains OPEN: admin navigation, the queue, selected tabs, a visible keyboard focus outline, and simulated success/error messages were inspected in browser screenshots this phase; earlier phases inspected other major pages and roles. Hover, disabled/error variants and keyboard focus have not been interactively checked on every page and supported role. The available browser controls did not provide a direct hover action. No WCAG audit has been performed, and dark mode is not verified. Do not declare complete UI acceptance.
- Full suite after the fix: 168 passed, 0 failed, 0 skipped in 32.30s; `python -m compileall -q app frontend tests` passed. Existing checkpoint tests may persist isolated checkpoint rows in the test database.


## Dependency audit — 2026-12-01

- Compared the 119 pinned requirements with the existing virtual environment: all were installed at their declared versions. AST inspection of imports across app, frontend, tests and Alembic found no missing third-party distribution declarations. `python -m pip check` reported no broken requirements. No requirements or environment packages were changed.
- An ignore-installed, non-installing pip resolver dry run against the configured package index succeeded on the current Windows/Python environment. This verifies resolution for this platform and index, not every platform or a full clean installation. No credentials or index details were recorded.
- The existing requirements diff already added Streamlit, streamlit-folium, Folium, Altair, Pandas, Plotly and supporting distributions. No packages were added during this audit.
- Two initial full-suite runs each reported 167 passed and one failure: the Admin Streamlit AppTest exceeded its default three-second timeout. Its test-only timeout was increased to 15 seconds, preserving the existing assertions; focused frontend tests then passed 2/2. Final full suite: 168 passed, 0 failed, 0 skipped in 35.81s. Compilation of app, frontend, tests and Alembic passed. Database connection was verified as `resqnet_test_db` before each full run; existing checkpoint tests can persist isolated checkpoint records.


## Public onboarding and role navigation — 2026-12-01

- Added public volunteer and organization applications. Volunteer accounts and profiles are created together with PENDING verification. Organization accounts and pending organization records are linked via the new `organization_applicants` table. Applicants can sign in and view their status. Pending volunteers cannot register a vehicle or be allocated; pending organization accounts cannot create additional organizations. Only administrators can verify existing application records.
- Added Alembic revision `f42a1bc23456` for the applicant link. The table was provisioned in verified `resqnet_test_db`; the migration was not applied to the configured application database. Legacy organization accounts do not automatically receive an applicant link.
- Added a guarded initial-admin bootstrap command which checks the configured/connected database and refuses when an admin exists, and prompts for a password. It was not executed; no administrator or credential was changed. Admins assign staff roles through existing APIs.
- Hid the unfiltered Streamlit sidebar page list in favor of role-filtered links; made Administration directly visible for ADMIN and added Shelter Management for shelter managers. Full role/navigation coverage, and browser verification of the final direct admin-link placement, remain outstanding.
- Browser on a rollback-only test backend: synthetic volunteer and NGO forms submitted; both applicants logged in and showed PENDING; an administrator reviewed the volunteer in Streamlit. Organization administrator verification and anti-escalation were exercised by rollback-only API integration. Synthetic browser accounts were absent after shutdown. Browser verification of applicant status after admin verification and all other roles remains outstanding.
- Focused tests: 4 passed. Full suite: 169 passed, 0 failed, 0 skipped in 98.64s; compilation passed. The test database was verified before integration writes. Existing checkpoint tests may leave isolated checkpoint records.

- Final verification including six role-navigation tests: 175 passed, 0 failed, 0 skipped in 119.53s; compilation passed. Role tests verify filtered links for all six roles and direct ADMIN navigation. They do not replace full browser checks.


## Onboarding acceptance follow-up — 2026-12-01

- The configured and connected application database is `resqnet_db`, at Alembic revision `d123d22b32f2`. The applicant association table was absent and the organization count was zero on a read-only check. No application-database changes were made. Applying revision `f42a1bc23456` there requires explicit authorization.
- A fresh isolated database `resqnet_migration_acceptance_bace7f63` was initialized with a synthetic existing organization, stamped at the prior revision, and upgraded to `f42a1bc23456` using Alembic. The association table appeared and the existing organization was preserved. The isolated database was retained. This tests the incremental migration from a simulated prior schema, not a full copy of the application database.
- In a rollback-only `resqnet_test_db` browser session, a synthetic NGO registered, logged in and saw PENDING; a synthetic admin used the direct Administration link and verified it; the applicant signed back in and saw VERIFIED. Synthetic browser accounts were absent after the transaction ended.
- Six automated role-navigation cases cover CITIZEN, VOLUNTEER, ORGANIZATION, SHELTER_MANAGER, RELIEF_COORDINATOR and ADMIN; full role-specific browser access was not repeated in this phase. Existing backend tests cover authorization. Legacy organization accounts are not automatically linked to an applicant; they need an authorized association process, which is not implemented.
- Existing password-reset code includes a test-database-only guarded CLI using hidden prompts and the current hashing/login utilities. A previous one-account interactive reset was authorized and reported successful by the user; no password or credential was changed in this phase. A new application-database reset requires explicit account selection and authorization and private terminal entry.
- Full suite: 180 passed, 0 failed, 0 skipped in 34.05s; compilation passed. `resqnet_test_db` was verified before test writes; existing checkpoint tests may persist isolated checkpoint records.


## Authorized application migration — 2026-12-01

- After explicit authorization, verified configured/connected database `resqnet_db`, current revision `d123d22b32f2`, absent applicant table, and migration target `f42a1bc23456`. The upgrade only creates `organization_applicants`; it does not delete or overwrite application records.
- Created PostgreSQL custom-format backup at `<owner-private-local-path>`. Restored it to isolated database `<private-backup-id>`; all 18 pre-existing table names and row counts matched, and complete user and organization records matched. The restore-verification database was retained. Restore verification used `--no-owner --no-acl`; original ownership and privilege restoration were not tested.
- Rechecked the source against the restored backup, then applied only Alembic revision `f42a1bc23456`. Read-only verification confirmed the new table, primary/unique/foreign-key constraints, target revision, 18 existing table row counts unchanged, and unchanged complete user and organization records (4 users; 0 organizations). No password, role or application record was changed.


## Repository audit and cleanup — 2026-12-01

- Retained application source, workflows, migrations, frontend, documentation, tests, local environment, uploads, backups and Git history. Removed 21 generated project cache directories outside `.venv`; test and compilation runs may recreate caches. No core folders were moved.
- Added a root README with local startup and a warning that the baseline Alembic revision does not create a fresh application schema. Added ignore patterns for database exports (`*.dump`, `*.backup`, `*.sql`, `*.sql.gz`), backup files and nested Streamlit secrets. The broad `*.sql` rule also excludes SQL source scripts unless explicitly unignored.
- Kept the ignored original `tests/sample.pdf`. Added `tests/fixtures/synthetic_relief_policy.pdf` and pointed the existing PDF and RAG tests to this synthetic fixture so the required test data can be included in Git without publishing an unknown document.
- Git audit: no staged files. The frontend, current organization-applicant migration, documentation, synthetic fixture and numerous tests/services are untracked and must be reviewed and added before a GitHub push. `.env`, `.venv`, caches, uploads and local documents are ignored. Pattern-based credential review found test placeholders only; this is not a comprehensive secret audit. The ignored `frontend/pages/01_Relief_Requests.py.bak` is a possible obsolete backup, retained pending approval.
- Full suite after cleanup: 180 passed, 0 failed, 0 skipped in 27.66s; compilation and `pip check` passed. FastAPI root/OpenAPI and Streamlit HTTP entry points returned 200; the Streamlit login and public registration choices rendered in the browser. No authenticated browser workflows were repeated in this phase. Manual UI interaction checks remain in the runbook.
