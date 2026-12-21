# ResQNet local MVP runbook

## Start the application

The root `.env` is the single local configuration file. FastAPI reads backend
settings from it; Streamlit reads only the public `RESQNET_API_URL`. Normal
startup does not require the manual-acceptance tracker or a private session
folder. Local provider modes remain explicit in `.env`; production continues to
fail closed for mock identity and OTP providers.

In the first PowerShell terminal, from `<project-root>`:

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 18000
```

In a second PowerShell terminal, also from `<project-root>`:

```powershell
.\.venv\Scripts\Activate.ps1
streamlit run frontend/app.py --server.port 18501
```

Open `http://localhost:18501`; the backend is at `http://localhost:18000` and
`http://localhost:18000/docs`. Streamlit uses `RESQNET_API_URL` if set,
otherwise `http://127.0.0.1:18000`. The backend and frontend must use the same
intended environment. Startup does not create, reset or delete a database. Stop
each service with Ctrl+C; database records remain in place.

Keep `.env` private and Git-ignored. The database password must remain
URL-encoded. Rotate credentials that were exposed before cloud deployment.
Never print or commit connection strings or credentials.

## Current consolidated local state — 2026-12-11

- Root `.env` targets permanent `resqnet_db`; FastAPI and Streamlit share this
  application environment. Local ports are 18000 and 18501.
- The database is at revision `9c21d6f0a7b3` and has five accounts: one
  administrator, two citizens, one NGO and one volunteer. The database enforces
  at most one administrator and retains unique email and phone rules.
- Existing `resqnet_db` accounts were preserved. The acceptance administrator
  and one non-conflicting citizen were imported. A second acceptance citizen
  with a duplicate phone was excluded and remains in its source DB and verified
  backup. Do not drop either source database until separate owner approval.
- Legacy knowledge storage contains two documents, two versions, three chunks
  and three vector(2048) embeddings. Original files remain in
  `uploads/documents`; they are private and inactive pending administrator
  review. Local filesystem storage persists on this machine and via the Compose
  bind mount. Cloud deployment requires a protected durable volume or approved
  object store mounted at `RESQNET_DOCUMENT_STORAGE_DIRECTORY`.
- Backups and the restricted workspace archive are outside the repository under
  `<owner-private-local-path>`. Do not remove the archive
  or source databases before the owner's final confirmation.

Historical audit sections below record earlier DB selections and service states
as of their dates. Use this section and the newest development checkpoint for
the current consolidated state.

## Authentication and first administrator

Citizen accounts register through `POST /users/`; volunteer accounts through
`POST /users/register-volunteer`; NGO accounts through
`POST /users/register-ngo`. The legacy `/users/register-organization` route remains
available for compatibility. Public registration payloads cannot set their role.
Login is `POST /users/login`; administrators must include a current TOTP or an
unused recovery code in `mfa_code`. The API issues a short-lived access token and
a rotating refresh token. Logout revokes the session server-side.

An operator generates the single-use administrator initialization token from the
project folder after the migration is applied:

```powershell
python -m app.core.bootstrap_admin --database resqnet_db --generate-token
```

The 24-hour token value is saved outside the repository in the current Windows
account's private `<owner-private-local-path>` file.
Submit it with the first-admin details to `POST /auth/admin/initialize` over
HTTPS. The response contains a one-time authenticator enrollment token and
provisioning URI. Confirm enrollment at `POST /auth/admin/mfa/confirm` with the
first TOTP code, then save the one-time recovery codes securely. The initialization
token is consumed atomically; deleting or disabling the admin will not reopen it.

For lost authenticator access, an authorized operator must verify the admin's
identity out of band, then run:

```powershell
python -m app.core.bootstrap_admin --database resqnet_db --recover-admin-mfa admin@example.com
```

This revokes the admin's sessions and saves a new enrollment token and TOTP URI in
`<owner-private-local-path>`. Complete the same MFA-confirm
step promptly. The active installation uses `MFA_ENCRYPTION_KEY` and
`RECOVERY_CODE_HMAC_KEY` independently. Existing TOTP ciphertext was migrated to
the versioned Fernet format, and recovery codes have since been replaced with
versioned digests. Unversioned MFA ciphertext can only be read using the explicit
`MFA_ENCRYPTION_LEGACY_KEY`; it is never derived from `JWT_SECRET_KEY`. Do not
restore retired application/recovery legacy keys. Never send setup tokens, TOTP
secrets, recovery codes, or keys through logs or source control.

### E7A cryptographic key ownership and approved rotation

`JWT_SECRET_KEY` is reserved for JWT signing and validation. New persisted
application digests use `APP_HMAC_KEY` with versioned, purpose-bound inputs
(`h2_<purpose-code>_...`): auth sessions, administrator setup, password recovery,
mobile and delivery OTPs, provider subject references, webhook event IDs,
identity-card JTIs, and relief request idempotency/payload fingerprints. TOTP
ciphertext uses `MFA_ENCRYPTION_KEY` (Fernet); new recovery-code digests use
`RECOVERY_CODE_HMAC_KEY`. Provider webhook signatures remain under the separate
`IDENTITY_WEBHOOK_SECRET` and a five-minute signed timestamp window.
Short fixed purpose codes keep digests within existing database column widths;
the HMAC input still includes the full purpose name.

| Stored value / consumer | Storage and lifetime | Legacy compatibility and key change effect |
| --- | --- | --- |
| JWT access/refresh, MFA enrollment and identity-card tokens | Signed tokens; access default 30m, refresh 7d, enrollment 10m, card 30–900s; refresh session also in `auth_sessions` | Signed only by `JWT_SECRET_KEY`; changing it invalidates outstanding JWTs. Revoke persisted sessions during an approved rotation. Cards/enrollment links must be reissued. No old JWT signing fallback is supported. |
| Refresh-session digest | `auth_sessions.token_digest`; row expires with refresh lifetime and is revoked on logout/rotation | Do not accept legacy refresh digests after cutover. Revoke all session rows before activating the new digest/JWT keys. |
| Administrator setup-token digest | `admin_initialization.token_hash`; single-use, 24h | The permanent setup record is consumed; no legacy verification is needed and setup must remain closed. |
| Password recovery digest | `password_recovery_tokens.token_digest`; 30m, single-use | Consume/revoke outstanding rows before cutover; legacy reset tokens must not remain accepted under the new key. |
| Mobile OTP digest and phone lookup digest | `otp_challenges.secret_digest` and `phone_digest`; 5m plus attempt/cooldown controls | Revoke/remove open challenges before cutover; no legacy OTP or phone-digest candidate remains enabled afterward. |
| Delivery OTP digest | `delivery_otp_challenges.token_digest`; 5m, attempt-limited | Revoke open challenges before cutover; no legacy delivery OTP remains accepted. |
| TOTP seed ciphertext | `admin_mfa_credentials.secret_ciphertext`; persistent while MFA enrolled | Existing unversioned Fernet ciphertext requires the old key for decryption. Transactionally re-encrypt to `fernet:v2:` before removing legacy decryption. |
| Recovery-code digests | JSON in `admin_mfa_credentials.recovery_code_digests`; one-use, no expiry until consumed/replaced | Current digests are `v2$` and use only `RECOVERY_CODE_HMAC_KEY`. The owner replaced the prior codes; no unversioned digests remained in the last verified database check. |
| Provider identity subject digest | `identity_verifications.provider_subject_digest`; persistent until retention purge | Query current and explicit legacy candidates while migrating. Keep legacy verification key until retained rows are migrated/purged. Pseudonymous uniqueness signal, not an identity credential. |
| Identity webhook event ID digest | `identity_webhook_events.event_id_digest`; persistent idempotency ledger | Query old and new candidates to preserve replay/idempotency. Keep legacy key until rows are migrated or ledger retention ends. Signature key remains `IDENTITY_WEBHOOK_SECRET`. |
| Identity-card JTI digest | `identity_card_tokens.jti_digest`; expiry 30–900s and revocation recorded | JWT rotation invalidates old card tokens; revoke old rows before cutover and do not accept legacy JTI digests. |
| Relief idempotency/payload fingerprints | `relief_requests.idempotency_key` and `idempotency_payload_digest`; persistent with request | New values use purpose-separated HMAC. Existing values use legacy candidates; migrate only if raw idempotency inputs are available. Do not alter request history. |
- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.
| Geocoder cache key | Process-local cache, short-lived | Uses app key when configured or a random process-local key; rotation only invalidates cache entries. |

Other audited hashes are not JWT-key consumers: the normalized webhook body
digest, LangGraph execution fingerprint, tracing API-key fingerprint, and
- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.
has no active writer in current source and is only cleared by retention purge.

`MFA_ENCRYPTION_LEGACY_KEY` is an optional migration-only compatibility setting
for old unversioned TOTP ciphertext. It must never be derived from the JWT key or
kept in normal runtime configuration after ciphertext migration. E7C retired
`APP_HMAC_LEGACY_KEY` and `RECOVERY_CODE_LEGACY_KEY`; active code rejects
unversioned application and recovery digests. Versioned values use dedicated
keys and are verified by exact purpose. If a required dedicated key is missing,
digest creation or MFA encryption fails closed rather than falling back to
`JWT_SECRET_KEY`.

No permanent values were changed for E7A. Before any future activation, take a
- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.
restore-verify it in an isolated tracked verification database. The protected
archive from 2026-12-12 is a recovery point, not a replacement for a fresh
pre-migration backup.

Approved rotation order (this documentation does not authorize execution):

1. Confirm a fresh backup and restore verification; schedule maintenance and
   privately preserve the current root `.env`.
2. Add generated `APP_HMAC_KEY`, `MFA_ENCRYPTION_KEY`, and
   `RECOVERY_CODE_HMAC_KEY`; provision the former JWT key only into the explicit
   legacy-only settings needed for old ciphertext/digests using protected
   handling. Never set a JWT legacy-signing or validation key.
3. Transactionally re-encrypt the administrator TOTP ciphertext to the
   versioned Fernet format; decrypt and verify with the new key before commit.
   Roll back on any mismatch; never export the TOTP seed.
4. Do not migrate recovery digests because their plaintext is unavailable.
   Keep the legacy key until the owner signs in with MFA, explicitly rotates
   recovery codes, saves replacements, and verifies the new digests.
5. In the same maintenance cutover transaction, revoke all auth sessions,
   unconsumed password-recovery tokens, open mobile/delivery OTP challenges,
   identity-card token rows, and any unconsumed initialization token. Initialization
   must already be consumed; abort if that invariant is false. This ensures no
   temporary credential depends on a legacy digest after key activation.
6. Preserve legacy lookup candidates only for provider subjects, webhook event
   IDs, and relief fingerprints. Migrate only records whose preimages are
   available; otherwise retain the key solely for these historical lookup
   purposes until records are purged or the retry/retention policy retires them.
7. After persisted digest dependencies are addressed, activate a new
   `JWT_SECRET_KEY`, revoke sessions, restart both services, and have the owner
   verify Administrator password plus authenticator and all portal logins.
   Existing JWTs will stop working. There is no legacy JWT verification path.
8. Rotate PostgreSQL separately: coordinate role-password change, update only
   the URL-encoded `DATABASE_URL` password in private `.env`, run a bounded
   connection check, restart services, and revoke the old password after success.
9. Remove each legacy setting only after a read-only inventory confirms no
   stored value depends on it. Keep the encrypted backup and old config through
   the rollback window.

Rollback before DB commit: roll back and restore prior `.env`. After MFA
ciphertext commit but before JWT cutover, keep both keys and restore only the
previous ciphertext from the pre-migration backup if needed. After JWT/session
cutover, restoring the old signing key requires matching pre-cutover sessions
or requiring fresh login; never restore the old database over new operational
data. PostgreSQL password rollback is a separate coordinated operation.

### E7B execution record — 2026-12-13

- A fresh custom-format `pg_dump` of `resqnet_db` was encrypted with AES-256-GCM
  and stored outside the workspace at
  `<owner-private-local-path>`.
- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.
  entries. The encryption key is a separate ACL-restricted file in that same
  private directory. The pre-migration root `.env` copy and manifest are also
  ACL-restricted there. The plaintext dump was temporary and removed.
- Restore was approved for the exact temporary DB
  `resqnet_e7b_verify_20261213`. Restore succeeded; all 57 public base-table row
  counts matched the source. Revision `d71a6c4f208e`, 52 application tables,
  four checkpoint tables, eight reference sequences, all five users, two
  documents, three chunks/embeddings at 2048 dimensions, pgvector 0.8.6, the
  consumed initialization row, confirmed admin MFA, and the single-admin index
  matched. Constraints, indexes and non-internal triggers also matched. Only
  that approved temporary database was then removed. The manifest records the
  successful restore verification.
- The root `.env` originally inherited access for broad Windows groups. Its ACL
  was corrected to the authorized operator, SYSTEM and Administrators before
  key activation. The post-change configuration backup has the same restricted
  ACL. No secret values were printed.
- (Historical E7B key-cutover details; subsequent E7C replacement and retirement
  results below supersede the legacy-key status recorded at that time.)
- In one transaction on `resqnet_db`, the existing administrator TOTP
  ciphertext was converted to `fernet:v2:` and its plaintext was compared in
  memory before/after using constant-time comparison; the seed was never shown.
  The existing recovery digest list was fingerprint-compared and left
  unchanged. All eight active auth sessions were revoked. No password-recovery,
  mobile OTP, delivery OTP or identity-card tokens were pending; the cutover
  token cleanup therefore changed zero rows in those tables. The administrator
  initialization row remained consumed.
- Read-only transaction checks after migration retained five users, two
  documents, three chunks and three embeddings. No schema, migration, public
  reference, account, password hash, recovery digest, document or embedding was
  changed. JWT signing now uses the staged candidate; outstanding JWTs are
  invalidated. The Administrator password hash is unchanged.
- PostgreSQL password rotation completed through the masked private operator
  helper after a preflight fix. Two earlier attempts rolled back without changing
  PostgreSQL or `.env`: one was blocked by restricted local database access, and
  one exposed that the psycopg/libpq wrapper requires encoded byte arguments.
  The corrected helper checks `PGresult` status, updates only the URL-encoded
  root `DATABASE_URL`, validates the new connection, and rolls back on failure.
- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.
  `localhost:5432/resqnet_db`; URL parse/render round-trip passed. A restricted
  post-rotation `.env` backup and manifest entry were created. No password or
  connection string was displayed.
- Post-rotation read-only checks passed: Alembic revision `d71a6c4f208e`, 57
  public tables, five accounts (`ADMIN=1`, `CITIZEN=2`, `VOLUNTEER=1`,
  `ORGANIZATION=1`), one confirmed MFA record, consumed admin initialization,
  single-admin unique index, eight public-reference sequences, two documents,
  three chunks/embeddings at 2048 dimensions, and pgvector 0.8.6. Zero active
  authentication sessions remained after the planned JWT cutover. `alembic
  current` and `alembic check` passed without applying a migration.
- FastAPI and Streamlit were started on `127.0.0.1:18000` and
  `127.0.0.1:18501`. FastAPI root, OpenAPI, and administrator initialization
  status returned HTTP 200; setup reported initialized and unavailable. Streamlit
  returned HTTP 200. The owner confirmed successful Administrator sign-in and
  MFA after rotation. Citizen, Volunteer, and NGO sign-ins are still awaiting
  owner confirmation. (The then-current recovery-code endpoint status was
  superseded by E7C below.)
- Dependency check, FastAPI import (28 routes), SQLAlchemy mapper configuration,
  and `git diff --check` passed. Only existing Windows line-ending notices were
  reported by Git. Synthetic in-memory verification passed 75 cryptographic
  assertions, three refresh-session assertions, and three JWT assertions (old
  signing key rejected, current key accepted, expired token rejected). The
  stored MFA ciphertext decrypted under the dedicated key and produced a
  six-digit TOTP-format value without revealing the seed. Runtime logs were
  scanned against configured secret values and were clean.
- The owner personally confirmed successful sign-in and the matching dashboard
  for Administrator (including MFA), Citizen, Volunteer, and NGO after the
  JWT rotation. The browser automation inventory did not expose the owner's
  signed-in window, so portal screenshots/accessibility-tree inspection was not
  independently available. The owner signed out while switching roles and
  explicitly signed out of NGO; a subsequent read-only aggregate query showed
  zero active auth sessions across all roles. Historical session rows were all
  revoked (`ADMIN=7`, `CITIZEN=6`, `ORGANIZATION=8`, `VOLUNTEER=11`). Five
  in-memory RBAC cases passed, including denial of ADMIN-only access to each
  public role and valid NGO alias handling. No real recovery code was used.
- A final frontend configuration audit found that `frontend/services/api_client.py`
  called `dotenv_values()` on the entire root `.env`, retaining unrelated
  backend secrets in the Streamlit process. It now parses the file without
  storing values except `RESQNET_API_URL`. A synthetic in-memory isolation check
  passed, confirmed the API target remains `http://127.0.0.1:18000`, and the
  restarted frontend returned HTTP 200. No backend or database change was
  needed. Restricted runtime logs were scanned after the portal checks: no
  configured long secret values or account email addresses were found.
- (Historical E7B compatibility status; superseded by the E7C key-retirement
  and final verification sections below.)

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
- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.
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


## Location and role self-service

Citizen relief requests require an ACTIVE or RESPONSE disaster. Citizens may
submit a confirmed address without GPS or choose **Use current location** and
grant browser permission; they are not required to type coordinates. Browser
geolocation requires a supported secure context such as localhost or HTTPS.
Actual device permission and location acquisition have not been verified on the
user's device.

Volunteers can open **My Assignments** for their own tasks; staff update allocation
status. Verified NGO applicants can view their own inventory, vehicles and
volunteer totals on the organization dashboard; staff continue to make operational
record changes. Pending NGO accounts cannot access that overview.

On 2026-12-04 the focused tests passed 18 cases, and the full suite passed 192
tests with no failures or skips; compilation passed. Browser checks used
rollback-only synthetic data. Live SMTP delivery remains unverified; no email
was sent during this phase.

## Batch 4 identity verification operations

The default development configuration uses MOCK identity and OTP adapters. MOCK
results are synthetic and cannot be administratively marked VERIFIED or enable
field allocation. Production must set a real provider and MUST NOT use MOCK.
Provider-hosted verification, SMS delivery, and provider webhook callbacks are
not operational until a vendor adapter, current vendor contract, credentials,
HTTPS deployment, and secret rotation procedure are configured. The webhook
endpoint currently accepts the ResQNet normalized HMAC format only; it is not a
Surepass webhook implementation.

Identity endpoints are under `/identity`: submit/list verification, start and
confirm phone OTP, administrator queue/review, metadata retention purge, webhook
acceptance, and issue/verify/revoke ResQNet platform cards. Card QR tokens are
short-lived revocable platform credentials and must not be described as
Government-issued identity documents. Admin review should follow least
privilege, record a non-sensitive reason, and never request/store full Aadhaar
numbers or document images through these endpoints. Set
`RESQNET_IDENTITY_RETENTION_DAYS` only after confirming the applicable retention
policy; absent configuration, provider metadata retention is not automatically
scheduled. Live SMTP delivery remains unverified.

## Batch 5 disaster and location operations

Administrators create disasters as DRAFT, define at least one administrative
affected area, configure the epicentre and strictly increasing Red/Yellow/Green
radii, then activate. Administrator write operations use authenticated sessions
with confirmed MFA. ACTIVE and RESPONSE accept new relief requests; RECOVERY
allows existing operations to complete but rejects new relief requests; CLOSED
is historical and cannot be deleted. Legacy CONTAINED/RESOLVED values map to
RESPONSE/RECOVERY.

The API classifies a confirmed incident location from current server-side
configuration. Boundary-overlapping, stale, inaccurate, missing or unconfirmed
coordinates yield UNKNOWN/uncertain. Zone colors describe geographic exposure;
they do not establish safety or set request priority. Administrative-area and
circular-zone conflicts require manual review. Citizens can submit
`/emergency-reports/` without GPS, with incomplete identity checks, outside all
configured zones, or when no active disaster matches. A report is not a dispatch
guarantee.

Browser location is collected only after the user presses the location button
and confirms it is the incident location. There is no continuous tracking.
Geocoding is disabled by default (`RESQNET_GEOCODER_PROVIDER=DISABLED` and
`RESQNET_GEOCODER_APPROVED=0`). Enabling requires an approved provider, its
explicit self-hosted configuration, and `RESQNET_GEOCODER_APPROVED=1`. Do not
configure a public geocoder for private incident addresses; the canonical public
Nominatim endpoint and non-HTTPS remote endpoints are rejected. No public
Nominatim service has been reviewed or enabled. Actual device GPS and live
geocoder requests remain unverified.

Incremental revisions `065fee6399f3` and `2f3be91cd760` extend existing disaster
and location entities. The current head is `2f3be91cd760`. Check the active revision and metadata with
`python -m alembic current` and `python -m alembic check` in the protected
operator environment. Run database regressions only with
`scripts/run_batch5_regressions.py`, which provisions and cleans its tracked
disposable target through the harness.

## Batch 6 relief request operations

An authenticated CITIZEN submits `POST /relief-requests/` with an
`Idempotency-Key` header (16–128 characters) and the selected disaster,
assistance categories, confirmed incident location, affected population and
optional resource/urgency details. The API derives ownership from the session,
validates every category against the selected disaster, rechecks current
location and affected-area eligibility, then persists the request, status
history, location classification and any review-only fraud signals. A retry
must use the same key and payload; it returns the original request. Reusing a
key with a different payload returns HTTP 409. Use a new key for a genuine
additional request.

Citizens can list `/relief-requests/my-requests`, view their own
`/relief-requests/reference/{public_reference_id}`, see citizen-safe status
history and fulfillment progress, and cancel an eligible pending request by
reference. Public reference IDs are not credentials; ownership checks apply to
all lookups. Normal requests require an eligible ACTIVE/RESPONSE disaster and
confirmed eligible incident location. If location/disaster eligibility fails,
use `/emergency-reports/`; the report remains subject to human review and does
not guarantee dispatch. GPS, distance, zone and eligibility values from the
client are never authoritative.

Preliminary priority is a deterministic operational signal with reason codes,
not a diagnosis. Geographic exposure and priority are independent. Only an
administrator with confirmed MFA may override priority or review fraud flags;
signals do not automatically reject or deprioritize a request. Similarity is
privacy-aware deterministic text normalization and lexical comparison. AI
similarity and AI-assisted triage remain Batch 9 scope. English, Telugu and
Hindi descriptions are preserved as submitted Unicode; no translation service
is required.

The Batch 6 migration is `4a6d2b91c0e7` (parent `2f3be91cd760`). The active
database revision is `4a6d2b91c0e7`; the application table count remains 47.
Run relief regressions only with
`python scripts/run_batch6_regressions.py`. It provisions an independently
tracked disposable PostgreSQL database, migrates and checks it, runs bounded
tests, exercises downgrade/re-upgrade, and drops only the harness-registered
database. Never point database tests at `resqnet_db`.

## Batch 7 volunteer and relief operations

The current permanent application revision is `f9389a009a4f`. It retains 52
application tables, four LangGraph checkpoint tables, eight public reference
sequences, pgvector 0.8.6, and `vector(2048)`. A read-only verification is
available as `python scripts/verify_batch7_application_db.py`.

Volunteers declare availability per disaster; they may request an NGO
affiliation, which requires approval from the organization. NGOs can create
offers for their verified inventory, vehicles, shelters, or affiliated
volunteer capacity. Matching is recommendation-only. It uses confirmed
incident coordinates or a conservative administrative-area match and does not
predict travel time or route safety.

Only an approved human proposal can create a new allocation. Dispatch must
revalidate that approval and reserves stock/capacity transactionally. A
citizen can request a delivery OTP through the assignment API; the code is
short-lived, attempt-limited and never returned in API output. A verified
recipient phone number is required. `MOCK` delivery
does not send a real code. In production, configure and verify an approved OTP
delivery provider before relying on recipient OTP confirmation. An authorized
administrator can record manual delivery evidence with a reason. Resource
returns and inventory damage must be recorded through their ledger-backed
endpoints; direct inventory quantity edits are not supported.

Run the Batch 7 migration and focused integration cycle only with
`python scripts/run_batch7_regressions.py`; it uses and cleans a database
registered by the disposable test harness. The script tests upgrade,
downgrade/re-upgrade and schema consistency. `python
scripts/apply_batch7_application_migration.py` is the guarded incremental
operator path for `resqnet_db`; it validates the exact target database,
revision, table/sequence counts, Batch 1 backup folder and absence of duplicate
Batch 7 tables before applying `alembic upgrade head`.

AI resource orchestration and persistent HITL allocation proposals remain
Batch 9 work. The complete Streamlit assignment and inventory experiences
remain Batch 11 work. Live OTP delivery and end-to-end external notifications
have not been verified.

## Batch 8 policy knowledge operations

The permanent schema is at Alembic revision `b8a13f2c91d0`. Verify it without
changing data with:

```powershell
.venv\Scripts\python.exe scripts/verify_batch8_application_db.py
.venv\Scripts\python.exe scripts/check_batch8_application_schema.py
```

Run migration and RAG regressions only through
`.venv\Scripts\python.exe scripts/run_batch8_regressions.py`. This provisions,
tracks, verifies and cleans a unique disposable PostgreSQL database; it never
uses the permanent database for test writes.

An authenticated ADMIN with confirmed MFA can upload through `/documents/upload`
or `/documents/upload-batch`, inspect the persistent ingestion job, and call
the job's `/process` endpoint. Review metadata and retrieval citations before
activating a processed version with `/documents/{document_id}/versions/{version_id}/activate`.
Activation rejects unprocessed, expired, or unattributed policy versions.
Archive with `/documents/{document_id}/archive`; historical files/chunks are
retained for citation history. The old active version remains active if its
replacement processing fails.

The upload store defaults to `uploads/documents`, outside Git, with private
POSIX permissions (directory 0700, files 0600). On Windows, the application
removes broad inherited user grants and gives access to the owning account,
SYSTEM, and Administrators; verify the configured directory and existing files
with the deployment account before use. `RESQNET_DOCUMENT_MAX_BYTES`
defaults to 20 MiB (accepted range 1 KiB–100 MiB), and
`RESQNET_DOCUMENT_BATCH_MAX_FILES` defaults to 10 (range 1–25).
`RESQNET_RAG_RELEVANCE_THRESHOLD` defaults to 0.15 and
`RESQNET_INGESTION_LEASE_SECONDS` defaults to 3600 (bounded to 60–86400).
The embedding model remains `nvidia/nemotron-3.5-embed-1b`; storage is
`vector(2048)`, exact cosine plus PostgreSQL full-text candidates. No ANN index
is present.

`docs/policy_sources/pending_review/` is not watched by ingestion. Five PDFs
were retrieved from allowlisted official sources and validated as readable;
their issuers, URLs, checksums, versions and review limitations are in
`docs/policy_sources/SOURCE_MANIFEST.md`. These files remain pending owner
review; none was ingested, embedded, uploaded, or activated. The owner must
upload official documents through the authenticated API and explicitly activate
validated versions. Current Telangana, Ranga Reddy and Shamshabad official
plans were not located in the reviewed source pages. Do not substitute
unofficial copies.

Batch 8 ingestion is administrator-triggered through the API and stores job
progress, locks and leases in PostgreSQL. It can be retried after a process
restart, but no always-on worker is deployed in this batch. Batch 12 deployment
must define and supervise the worker lifecycle (startup, bounded concurrency,
lease recovery, graceful shutdown, health/metrics and restart behavior) before
relying on unattended processing.

The nine-agent Supervisor is available through the authenticated
`/ai/supervisor/proposals` route. Allocation approval requires an active
administrator session with confirmed MFA. Review the exact proposal at
`/approvals/{approval_id}/review`; decide with `PATCH /approvals/{approval_id}/decision`
using `APPROVED`, `REJECTED`, or `REQUEST_REVISION` (rejection and revision
require written remarks). Approval executes the same approved plan through the
transactional Batch 7 reservation/allocation service. Dispatch remains a
separate ADMIN-authorized call to `/allocations/{allocation_id}/dispatch` and
rechecks the live approval and resources. A failed AI run is retained for
manual review; the ADMIN-only `/ai/supervisor/proposals/manual` endpoint uses
persisted facts and deterministic services without NVIDIA.

Batch 9 migration `c9b7d51a4e20` is active. To run its isolated regression
and migration cycle, use:

```powershell
.venv\Scripts\python.exe scripts\run_batch9_regressions.py
```

This creates and registers a unique disposable PostgreSQL database, applies
all migrations, runs the nine-agent/approval tests, checks metadata, performs
downgrade/re-upgrade, and removes only that tracked database. The separate
live-provider smoke is opt-in and uses synthetic data only:

```powershell
.venv\Scripts\python.exe scripts\run_batch9_live_nvidia_smoke.py
```

The full Streamlit knowledge, administrator review and citizen/responder
portal experiences belong to Batch 11. Role chat APIs are implemented in Batch
10, but the complete Streamlit chat experience remains Batch 11. Always-on
notification delivery and worker supervision belong to Batch 12.

## Batch 9B corrective integration verification

- Resource, shelter and volunteer candidates must come from `app.services.relief_operations.match_resources`; do not duplicate that eligibility logic in agents. Recommendations never reserve inventory. The persisted proposal includes supported quantity, unit, actual reference, availability, policy/configuration evidence, partial fulfillment and explicit shortage details. For a vehicle-backed inventory plan, submit `vehicle_cargo_weight_kg`; the backend checks it against selected vehicle capacity.
- Supervisor routing uses persisted request categories and quantities. Location, role-filtered policy retrieval and proposal validation remain required. The result includes executed/skipped agent names and reasons.
- The approval route performs row locking, exact proposal validation, revalidation and checkpoint/allocation work on a shared PostgreSQL transaction. A failure before commit rolls back both workflow checkpoint progress and business writes. After commit, a repeated decision resolves to the existing allocation; the database uniqueness guard is the final duplicate defense. Dispatch remains a separate authorized operation.
- Live service-backed evidence: a tracked-disposable test ran NVIDIA embedding/query embedding and structured Intake, retrieved an active synthetic policy citation, queried real synthetic PostgreSQL matching data, interrupted for approval, approved with a confirmed-MFA synthetic administrator, reserved stock/shelter capacity, created allocation/assignment, dispatched separately, and persisted one deduplicated pending notification. A 60 requested/50 available shortage remained explicitly unfulfilled with no reservation. A pending email status is not evidence of SMTP delivery.
- The default regression harness invocation and permanent DB postflight result are recorded in `DEVELOPMENT_CHECKPOINT.md`. Keep all generated synthetic data in harness-managed databases; never point this workflow at `resqnet_db` for tests.

## Batch 10 role chatbot API

The shared, authenticated backend exposes `/chat/permissions` and
`/chat/conversations` operations for create/list/history/rename/clear/delete,
message submission and retry. The authenticated role is loaded from the
existing session; clients cannot select a role or user ID. Admin chat requires
the existing confirmed-MFA session. `RELIEF_COORDINATOR` does not receive a
public chatbot.

The four assistants use fixed read-only tool allow-lists and the existing
document retrieval service. Policy answers cite `P#`; persisted operational
facts cite `O#`. The chatbot has no tool capable of approving allocations,
dispatching resources, modifying inventory, managing disasters or uploading
policies. For immediate danger, the deterministic response directs users in
India to 112 and states that chat is not dispatch and does not guarantee
rescue.

Chat is currently non-streaming so policy and operational evidence can be
checked before the complete reply is returned. A failed/stale turn can be
retried with the same client turn UUID. Context is bounded to eight history
messages by default (`RESQNET_CHAT_HISTORY_MESSAGES`, capped at 16); the
provider timeout uses `RESQNET_CHAT_TIMEOUT_SECONDS` (default 25 seconds,
bounded to 5–60 seconds). Requests are limited to 4,000 characters. All chat
read/write/retry endpoints use the shared PostgreSQL rate limiter.

PII handling removes common phone/email/long-ID/OTP/password/token patterns and
coordinate pairs. Explicit and address-shaped text is omitted from persistence
and provider calls when recognized. These heuristics cannot identify every
arbitrary address or secret format; users should not put private locations,
identity data or credentials into chat. Application logs contain role, route,
status, language, a turn correlation UUID and fixed failure codes only. Chat
LangSmith callbacks remain disabled until a metadata-only sanitized tracing
adapter is reviewed.

Batch 10 migration `a102b9c4e70` is active. To run its isolated API/regression
and migration cycle, use:

```powershell
.venv\Scripts\python.exe scripts\run_batch9_regressions.py tests/test_chatbot_api.py tests/test_chatbot_contracts.py
```

The harness creates and tracks a unique disposable PostgreSQL database, applies
all migrations, runs the selected tests, checks metadata, performs downgrade /
re-upgrade and removes only that tracked database. To intentionally run the
live NVIDIA acceptance case, set `RESQNET_CHAT_LIVE=1` in the local test
process and use the same harness with `-k live_nvidia`; it writes synthetic
policy/chat data only to the disposable DB. Never enable it against
`resqnet_db`.

This batch implements backend APIs and response contracts, not the chat UI.
Streamlit conversation panels, role-specific dashboard integration and
end-to-end browser flows remain Batch 11.

Batch 10 final independent QA (2026-12-09): the targeted API/contract suite passed
43 tests with one expected opt-in live NVIDIA skip; that live test passed separately.
New isolated checks cover six role-based policy visibility combinations, persistence
from a newly created database session, sensitive value omission from serialized
provider JSON captured before transport, provider timeout fallback, and durable safe
handling of database-tool errors. The disposable migration lifecycle passed and its
tracked database was cleaned. The permanent database remains at `a102b9c4e70` with
no chatbot or operational test data. See `docs/BATCH10_REQUIREMENT_TRACEABILITY.md`
for evidence, coverage gaps and known limitations.
Additional ownership regression: a confirmed-MFA administrator was denied access to
another user's private conversation (1 passed in an isolated tracked DB).
A final Telugu-English synthetic live smoke selected Telugu/GENERAL but returned the
safe fallback; mixed-script generation quality remains unverified, and the sanitized
provider failure did not expose a more specific cause. No database was used.

## Batch 11 Streamlit frontend

Start the backend with the existing backend environment and the frontend with
its own URL-only environment. See [FRONTEND_USER_GUIDE.md](FRONTEND_USER_GUIDE.md)
for local and Docker Compose commands. The Compose file does not create a new
database; configure the API container to use the existing PostgreSQL service.
The frontend calls FastAPI only and must not receive backend credentials.

The Streamlit app exposes role-isolated Citizen, Volunteer, NGO and
Administrator navigation, reuses the accepted role-aware APIs, and offers a
low-bandwidth map fallback. GPS remains user initiated. Document ingestion is
admin-triggered and there is no always-on worker in this batch. Full role
journeys, real device GPS persistence, mobile rendering, Docker connectivity,
SMTP delivery and worker supervision require separate verification; worker,
notification and deployment operations remain Batch 12 scope. See
`docs/BATCH11_REQUIREMENT_TRACEABILITY.md` for the implementation evidence.

### Batch 11 independent QA note — 2026-12-09

For isolated browser QA, start `scripts/serve_batch11_disposable.py` as
documented in `FRONTEND_USER_GUIDE.md`. It launches FastAPI and Streamlit only
after migrating a harness-tracked disposable database, and removes only that
tracked target after both services stop. Verify `.test-databases.json` is empty
afterward. The final independent review recorded 12 focused frontend and
geolocation tests passing plus 78 isolated backend regressions passing with
two opt-in live NVIDIA skips. Permanent database verification was read-only;
the schema remained at `a102b9c4e70` with no checked synthetic records. Batch
11 is not acceptance-ready until the six authenticated browser journeys and
responsive/GPS/map/RAG/chat UI checks are completed. AppTest's Windows runner
currently blocks before the page script starts. Docker runtime was not checked
because Docker CLI is unavailable.

## Final configuration and administrator continuity audit — 2026-12-10

### Local configuration

- Keep all local configuration in the root `.env` and `.env.example`. Streamlit reads only the public `RESQNET_API_URL`; it must not receive database, JWT, NVIDIA, SMTP, identity or other backend secrets.
- `DATABASE_URL` and `JWT_SECRET_KEY` are required for backend startup. `ALGORITHM` defaults to HS256, access tokens to 30 minutes and refresh tokens to seven days. NVIDIA clients require `NVIDIA_API_KEY` when called; the embedding model defaults to the verified `nvidia/nemotron-3.5-embed-1b` (2048 dimensions). SMTP requires host, username, password and sender; port defaults to 587. Configured values do not prove email delivery.
- Set `RESQNET_ENVIRONMENT=production` explicitly in production. MOCK identity and OTP fail closed in production. `development`/`test` must be explicit for local mocks. Keep synthetic email in CAPTURE mode unless live delivery is intentionally configured and approved.
- Do not store migration or test-harness URLs/flags in normal `.env`. `RESQNET_MIGRATION_DATABASE_URL`, `RESQNET_ALLOW_APPLICATION_MIGRATION`, `RESQNET_TEST_DATABASE_URL` and related harness flags are process-only. The backend example documents these without credentials. The frontend example has no backend secrets.
- Docker Compose maps host ports 18000 and 18501 to container ports 8000 and 8501. If PostgreSQL is on the host, `localhost` inside the API container is the container itself; use a host-reachable DB address such as `host.docker.internal`. The direct PowerShell commands below use local `localhost` and remain the recommended owner workflow.
- `.dockerignore` excludes `.env` files, private acceptance material, local DB trackers/backups, uploads and development/test artifacts. Dockerfiles also copy explicit application paths. Root requirements still include some frontend dependencies duplicated in `frontend/requirements.txt`; do not remove them until a backend-only split is separately tested.

### New independent installation

1. Install PostgreSQL, make pgvector available, and create a new database owned by the developer's own DB role.
2. Clone the repository, create a Python 3.12 environment, and install the root and frontend requirements.
3. Copy root `.env.example` to `.env`. Use only the developer's own DB credentials and independently generated JWT secret. Keep provider keys optional until intentionally configured. Streamlit reads only `RESQNET_API_URL` from root configuration.
4. Set `DATABASE_URL` to the new DB. In the migration PowerShell process, set `RESQNET_MIGRATION_DATABASE_URL` to the same URL. If the DB is named `resqnet_db`, also set `RESQNET_ALLOW_APPLICATION_MIGRATION=1` for that process. Run `alembic upgrade head`, then remove those process variables. Ensure the migration role can create/use pgvector.
5. Initialize LangGraph-owned tables separately with `python -m app.ai.workflows.setup_checkpoints --database <exact-db-name>`.
6. Generate an operator-private one-time administrator token with `python -m app.core.bootstrap_admin --database <exact-db-name> --generate-token`. Complete initialization, authenticator enrollment and recovery-code storage through the supported API. Each installation creates its own administrator; no credentials, MFA secrets, DB access or provider keys are shared.
7. Start FastAPI and Streamlit using the two local commands in “Start the application.”

### Preserve the current administrator during deployment

No administrator or database migration is authorized or performed by this audit. Do not copy the acceptance DB wholesale. After approval, use an encrypted, restore-tested backup and allowlisted migration containing only the intended admin identity/email, stable public reference, password hash, role/status, confirmed MFA ciphertext and replay state, unused recovery-code digests, and consumed initialization state. Current JWT signing, application HMAC, MFA encryption and recovery-code HMAC use separate keys. Recovery codes have been replaced and the prior recovery digests retired; the last verified MFA ciphertext is versioned. The active runtime must fail closed if a required dedicated key is missing, and must never derive an application digest or MFA key from `JWT_SECRET_KEY`. Any residual legacy MFA ciphertext requires an explicit `MFA_ENCRYPTION_LEGACY_KEY` supplied only for a controlled migration. Rotate JWT only after an approved backup, session invalidation and successful existing-admin password/authenticator verification. Do not reset the admin password during migration.

Exclude synthetic acceptance users/identity records, sessions, OTP and password-recovery tokens, disasters, requests, allocations, documents, embeddings and other synthetic operational data. Migration requires a separately verified backup/restore, explicit production DB target, owner approval and post-migration MFA login check. E7B recorded completion of PostgreSQL password rotation; verify the current deployment secret is the rotated value before deployment. No production migration is authorized by this runbook entry.

### Audit evidence and limits

On 2026-12-10, read-only verification confirmed the configured tracked acceptance DB, revision `a102b9c4e70`, pgvector 0.8.6, 53 application tables, four LangGraph checkpoint tables, one confirmed administrator MFA credential and a consumed initialization record. Role aggregates were one ADMIN and two CITIZEN; the selected DB had no VOLUNTEER or ORGANIZATION users. No `resqnet_db` records were queried or changed. A temporary service launch returned HTTP 200 for root, OpenAPI and Streamlit health, but those processes did not remain active after the launch command ended. A supervised Uvicorn attempt then failed to bind with Windows `WinError 10013`, so run the direct commands from the owner's Cursor terminals for continued testing. The owner confirmed Citizen sign-in, but the authenticated Edge tab was not exposed to the computer-use session; no signed-in page was independently inspected and no authentication form was submitted.

The final focused tests passed: identity/security/Admin-role protections **19 passed** and frontend auth/navigation **25 passed**; dependency and compilation checks passed. Read-only `alembic check` found no new operations at revision `a102b9c4e70`. SMTP, SMS, SurePass and current live NVIDIA calls were not performed. Email verification and email OTP are not implemented; mobile OTP currently has only a simulated provider; the SurePass boundary fails closed; LangSmith callbacks are disabled. Prior manual GPS permission evidence does not verify coordinate accuracy or API persistence.

### Repository and deployment security audit (2026-12-11)

The project’s `.gitignore` excludes local env files (allowing only examples), virtual environments, database trackers/backups, uploads, test documents and local SQL exports. `.dockerignore` plus explicit Dockerfile COPY lists keep environment files, backups, trackers, uploads, scripts, tests, docs and local notes out of images; Compose passes backend configuration at runtime and mounts uploads separately. Review the ignore files in Git before any published build. No image or Git push was made.

No static repository-root serving is configured; the original document download route requires ADMIN. `scripts/` contains developer and QA utilities, not production runtime dependencies. Do not run the auto-cleaning disposable runner for retained acceptance data. The verified direct commands are `uvicorn app.main:app --reload --port 18000` and `streamlit run frontend/app.py --server.port 18501`. Ordinary local startup no longer depends on the manual-acceptance tracker/session.

The 53-versus-52 count difference is a counting convention: prior evidence shows 52 application tables, four LangGraph tables and one `alembic_version` table (57 public tables total). Migration `a102b9c4e70` adds chatbot columns/indexes without a table. A fresh live recount was blocked by a bounded localhost PostgreSQL timeout. See the development checkpoint for evidence scope and the selected acceptance DB role counts.

### Post-consolidation review workflow notes — 2026-12-11

Administrator review actions use the existing authenticated FastAPI endpoints; do not invoke review updates with SQL or bypass MFA. Pending, under-review, and on-hold items can be filtered; hold, reject, and suspend require an explanation. A decision is recorded in the existing verification history and audit log, with an in-app notification created in the same transaction. A verified volunteer or NGO remains subject to phone and genuine (non-MOCK) identity prerequisites. Use `d71a6c4f208e` as the current database revision.

The isolated migration test passed and Alembic reported no drift on `resqnet_db`. The local database still contains the expected five user accounts and existing knowledge-base content, with no synthetic operational records. The current browser was only verified on public/auth pages; obtain the owner’s Administrator sign-in in the browser before testing live review actions. Do not drop either source database until the owner separately approves the final consolidation results.

On a direct protected Streamlit page refresh, the new page guard rechecks the bearer session using `GET /users/me` before displaying content. If the session has ended, the page routes to the correct role sign-in page. A transient backend outage presents a retry message; it does not silently show cached private content. The owner must sign in again after a full Streamlit process restart.

The Administrator account list distinguishes Citizens whose account exists but whose separate Citizen profile is incomplete. Their `RSQ-CIT` profile reference is assigned when the profile is created; do not invent one. The registered-Citizen dashboard metric counts Citizen user accounts for Admin, while coordinator views remain based on authorized profile data.

Admin role or active-status changes require a reason and second-step confirmation. The API locks the target record, rejects no-op decisions, writes audit history and an in-app notification in the same transaction, and revokes the target’s active sessions when appropriate. Keep the last-Admin, self-protection, and ADMIN-role restrictions.

### Current corrective verification — 2026-12-12

- Read-only query confirmed the single Administrator has persisted reference `RSQ-ADM-000001`. The Administrator reference is on the user account; missing Citizen references are due to missing linked Citizen profiles and are unrelated.
- Review forms now label available transitions in plain language (`Approve`, `Reject`, `Keep on Hold`, `Move to under review`). Approval/rejection remains a deliberate confirmed Administrator action; do not test those actions against a real account without owner approval.
- The browser session was not available to the computer-use surface and the local services did not answer health requests on ports 18000/18501. The owner-reported dashboard is not independently verified in this run. To finish, keep the signed-in Administrator tab open in the controllable browser and make sure the already-configured FastAPI/Streamlit services are running. Then continue with page rendering only; do not submit live decisions.

### Optional LangSmith monitoring (E6)

Tracing is off by default. The application sends only explicitly allowlisted operational metadata and never chat, prompt, policy-document, request, or graph-state content. To test after the owner provides a LangSmith API key, enter it locally as `LANGSMITH_API_KEY`, set `LANGSMITH_PROJECT`, and explicitly opt in using `RESQNET_LANGSMITH_TRACING=true`; first use synthetic content only and inspect the resulting trace fields. Do not enable generic LangChain/LangSmith auto-tracing switches. If LangSmith is unreachable, ResQNet operations continue and telemetry may be dropped. Do not use traces as audit records.

Paid Surepass and SMS verification remain deferred. MOCK identity/OTP is not real verification. SMTP welcome/recovery mail does not constitute email verification. Emergency reporting remains accessible without completed identity verification.

### E7C â€” Recovery-code replacement and legacy-key retirement (completed 2026-12-13)

Administrator recovery codes can be replaced at **Administrator Settings â†’ Security**. The API requires an authenticated ADMIN session, the current password, explicit confirmation, and a fresh unused TOTP code. A per-administrator transaction lock prevents concurrent replacement. On success, the server atomically invalidates all previous digests, stores only purpose-specific `v2$` HMAC digests, advances the TOTP replay marker, and records a privacy-safe audit event. Plaintext replacement codes are shown once in the authenticated Streamlit session; save them securely before dismissing them. They are not emailed or written to application storage.

The owner completed replacement and acknowledged saving the new codes. Read-only verification confirmed all 10 stored digests are versioned, zero legacy digests remain, and one `ADMIN_RECOVERY_CODES_REPLACED` audit event exists. `RECOVERY_CODE_LEGACY_KEY` has been removed from runtime configuration, `.env.example`, and verification code. Recovery-code verification now rejects all unversioned digests, and issuance fails closed if `RECOVERY_CODE_HMAC_KEY` is missing. Do not restore the old key for routine operation. The retired setting remains recoverable only from the protected historical configuration backup/archive.

`APP_HMAC_LEGACY_KEY` was also retired after the read-only historical inventory found no dependent legacy identity, webhook, relief fingerprint/idempotency, or identity-verification digest records. Current purpose-bound HMACs use only `APP_HMAC_KEY`. JWT signing uses only `JWT_SECRET_KEY`; no old signing-key fallback was reintroduced.

The previous logout defect was caused by the frontend clearing the session for every HTTP 401, including a valid-session password/TOTP step-up rejection. It now keeps the session for `ADMIN_REAUTH_REQUIRED`. Transient profile verification failures retain the session and show a retry state without rendering private data. A failed step-up attempt receives a generic safe message; this intentionally does not say whether the password or TOTP was wrong. TOTP codes have a 30-second period and a used step cannot be replayed; use a newly generated code after sign-in.

Final verification on 2026-12-13: `resqnet_db` at `d71a6c4f208e`, 57 public tables, eight reference sequences, five accounts, one active MFA-confirmed Administrator, consumed setup state, single-Administrator index, two documents, three chunks and three vector(2048) embeddings, pgvector 0.8.6. FastAPI and Streamlit returned HTTP 200; setup remains closed. The Administrator session and Security page remained usable after backend restart. Synthetic tests verified one-use v2 recovery, replay rejection, legacy rejection, and frontend session preservation. No actual recovery code was read or tested by the agent.

No schema migration was needed. Alembic direct `current/check` remains guarded against the permanent database unless explicit migration authorization is provided; no guard bypass was used. The database revision was verified read-only. No other account, password, MFA enrollment, public reference, document, embedding, schema, credential, or operational record was modified. E7C is complete; stop before E8, Docker, deployment, or GitHub push.

### E7C final verification follow-up — 2026-12-13

Follow-up source review removed implicit JWT-derived fallbacks: application digests require `APP_HMAC_KEY`, new MFA encryption requires `MFA_ENCRYPTION_KEY`, unversioned application digests are rejected, and any legacy TOTP decryption requires the explicit migration-only `MFA_ENCRYPTION_LEGACY_KEY`. JWT remains used only for JWT signing/validation in these primitives. Nine synthetic cryptographic assertions, Python compilation, and dependency checks passed.

The immediately preceding read-only E7C database evidence recorded 10/10 versioned recovery digests, zero legacy digests, one replacement audit event, and the preserved five accounts, Administrator MFA/setup state, eight public sequences, two documents, three chunks and three vector(2048) embeddings at revision `d71a6c4f208e`. In this follow-up, local PostgreSQL and application ports 5432, 18000 and 18501 were unavailable, so those values and HTTP health could not be freshly rechecked. No credentials or database records were changed.

E7B records the PostgreSQL password and JWT signing-key rotation as completed. Before cloud deployment, verify the rotated secrets are present in the deployment secret manager, preserve restricted access to the independent APP HMAC, MFA and recovery keys, and maintain a protected recovery backup. Do not perform further rotation without the approved procedure and owner authorization.

Security incident note: a diagnostic search during this review included root `.env` assignment lines in tool output and exposed the configured JWT signing, APP HMAC, MFA encryption and recovery HMAC key values. No values are reproduced here, and no credentials were changed. Treat all four keys as compromised and rotate them before production through a coordinated plan; recovery HMAC rotation must include controlled replacement of persisted recovery digests, and JWT rotation must include session revocation. Preserve administrator MFA access and verify it after the approved rotation.

The diagnostic redactor was hardened in E7D to recognize HMAC and encryption key environment-variable names; six synthetic redaction cases passed. Raw exception output should still not be emitted at trust boundaries. During this review, a diagnostic search accidentally exposed configured key values in tool output; treat those keys as compromised and follow the coordinated remediation notice above.

### E7D — Final security remediation verification — 2026-12-13

Read-only verification used only `resqnet_db`: PostgreSQL was reachable at `localhost:5432`; revision `d71a6c4f208e`; 57 public tables; eight reference sequences; five accounts (one active ADMIN, two CITIZEN, one VOLUNTEER, one ORGANIZATION); Admin reference `RSQ-ADM-000001`, password hash present, MFA confirmed, setup consumed and unavailable; single-Admin index present; two documents, three chunks and three 2048-dimensional vectors; pgvector 0.8.6. Ten recovery digests are all `v2$`, no legacy digests remain, and the replacement audit event exists. No writes or migration occurred.

FastAPI root/OpenAPI, Streamlit root, and the administrator initialization status endpoint returned HTTP 200; setup remains closed. Source/configuration checks confirmed dedicated APP HMAC, MFA encryption, recovery HMAC and JWT settings are distinct. The app HMAC inventory found 37 session rows (32 revoked, five active Admin sessions, all using versioned digests), one consumed legacy-format setup digest, and zero records in the inspected recovery-token, OTP, delivery-challenge, provider-subject, identifier, webhook-event, identity-card or relief-fingerprint fields. The consumed setup digest cannot reopen setup. Current TOTP ciphertext is versioned; no MFA seed or digest values were read.

E7D hardened `app/core/security.py` against implicit JWT-derived APP HMAC/MFA fallbacks and made missing dedicated keys fail closed. Legacy unversioned TOTP decryption requires the explicit migration-only `MFA_ENCRYPTION_LEGACY_KEY`. `app/core/safe_diagnostics.py` now recognizes HMAC/encryption key environment names for redaction. Nine synthetic cryptographic assertions and six synthetic diagnostic-redaction cases passed; app compilation/import, mapper configuration, `pip check`, and `git diff --check` passed.

#### Exposed-key rotation procedure — awaiting owner approval

The four configured key values were exposed in diagnostic output during E7C/E7D review and must be treated as compromised. Do not edit `.env` keys independently. Use this order in a planned maintenance window:

1. Create a fresh encrypted, restore-verified backup of `resqnet_db`; make an ACL-restricted backup of `.env`. Generate four independent replacement keys into a protected local secret store and verify permissions without printing values.
2. Stop application workers. Transactionally re-encrypt the existing `fernet:v2:` TOTP ciphertext from the old MFA key to the staged new MFA key, compare plaintext only in memory, and verify preservation before commit. Keep the currently enrolled authenticator; consider re-enrollment only if both ciphertext and its key may have been accessed.
3. Switch the recovery HMAC key and have the owner use Administrator Settings → Security with existing password and a fresh TOTP to replace recovery codes. This replacement is required again because the currently stored digests were keyed with the exposed recovery key. The owner saves the one-time codes; verify digest count/format and audit event. If the transaction commits but codes are not saved, replace them again under the same new key; do not restore old digests.
4. Switch APP HMAC and revoke the five active Admin refresh sessions. Revoke any pending short-lived tokens created since the last inventory. No other current APP-HMAC-dependent persistent records were found in the inspected columns; the sole setup digest is consumed and remains unchanged.
5. Rotate JWT signing key, revoke all sessions/outstanding tokens, update root `.env` under restricted ACLs, restart FastAPI and Streamlit, and verify health, database connectivity, setup closed, Administrator password+MFA login, and all portal logins with the owner's participation.
6. If a migration fails before commit, roll back using the encrypted backup and previous protected config. After new MFA ciphertext or recovery digests commit, prefer completing the rotation under the new keys; restoring old DB state would restore compromised key-dependent records. Reconcile the backup and configuration as one pair only under explicit owner authorization.

PostgreSQL password rotation and an earlier JWT rotation were recorded as completed in E7B; verify the current PostgreSQL credential in the deployment secret manager, and rotate the presently exposed JWT value again in this approved plan. No key rotation, recovery-code generation, account modification or database write was performed in E7D. No AWS credentials were inspected or disclosed. Do not proceed to E8, E9, Batch 12, deployment or GitHub push without separate approval.

### E7E — Approved key rotation complete — 2026-12-13

- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.

`MFA_ENCRYPTION_KEY` and `RECOVERY_CODE_HMAC_KEY` were activated with the services stopped. The existing confirmed Administrator TOTP ciphertext was transactionally re-encrypted under the new Fernet key; the decrypted seed matched in memory and was never displayed. The owner then replaced and privately saved recovery codes under the newly active recovery key. `APP_HMAC_KEY` and `JWT_SECRET_KEY` were activated in a second stopped-service cutover, and six active sessions were revoked. No password-recovery, OTP, delivery or identity-card tokens were pending. The consumed administrator setup row was preserved. Old JWT, APP HMAC, MFA and recovery values failed synthetic verification; the new keys passed synthetic checks.

Post-cutover FastAPI/OpenAPI, Streamlit and admin initialization-status checks returned HTTP 200; setup remains unavailable. Owner-confirmed sign-ins succeeded for Administrator with existing password and authenticator, Citizen, Volunteer and NGO. The final read-only database check confirmed revision `d71a6c4f208e`, 57 public tables, eight reference sequences, all five accounts, one active confirmed Administrator with reference `RSQ-ADM-000001`, two documents, three chunks, three `vector(2048)` embeddings, pgvector 0.8.6, 10 versioned recovery digests, zero legacy digests and two recovery replacement audit events. Sessions were 41 total, 40 revoked and one new active owner session. No schema migration or account creation occurred.

Only the four approved key settings changed in root `.env`; external provider credentials and the PostgreSQL URL were preserved. Retired APP/recovery legacy keys are absent from active config/source, and `app/core/security.py` fails closed without purpose-specific keys. The diagnostic redactor was improved and synthetic tests confirm key-valued environment settings are masked. No MFA ciphertext/seed was exposed alongside its key, so re-enrollment was not required. Before cloud deployment, stage the active secrets in a deployment secret manager and verify the PostgreSQL password rotation recorded in E7B; keep the DPAPI recovery bundle protected and do not rely on it as a portable cloud backup.

## E8 GPS, location and geocoding verification — 2026-12-13

Citizen location sharing is opt-in: the browser component invokes `navigator.geolocation.getCurrentPosition()` only after the user presses its button. It captures accuracy and browser timestamp, requires the user to confirm that the point is the incident location, and does not track continuously. Browser coordinates are not manually entered. Use `localhost` or HTTPS; plain HTTP on a non-localhost cloud host will not provide browser geolocation.

Address fallback is available in disaster discovery, emergency SOS and relief request screens. These screens accept administrative area/locality, city, district, PIN code and a landmark; landmark text is retained in the existing address field. SOS remains available without GPS or an active disaster. Location zone is determined by the backend and remains separate from emergency priority. Missing, unconfirmed, stale, inaccurate or boundary-uncertain GPS is classified UNKNOWN for review.

Location boundaries and GPS-to-discovery payload mapping received synthetic verification. The E8 focused run passed 15/15 checks, and 142 Python files parsed; SQLAlchemy mapper configuration and FastAPI import (28 routes) passed. A defect that made GPS-based disaster discovery submit incompatible metadata names was fixed in `frontend/components/portal_views.py`. Exact coordinates were removed from unnecessary Citizen UI display.

Geocoding remains disabled (`RESQNET_GEOCODER_PROVIDER=DISABLED`, approval off, no provider URL). The adapter permits only an explicitly approved self-hosted Nominatim-compatible service over HTTPS and rejects the public Nominatim host. It uses explicit API consent, authenticated/rate-limited routes, bounded timeouts/retries, a small process-local cache, and attribution. Do not send private incident addresses to a public geocoder; no public service has been enabled or called.

E8 did not complete live service/device verification: both local application health URLs refused connections, and the bounded read-only database check did not return. Thus browser GPS permission/acquisition, Streamlit-to-FastAPI persistence, live geocoder connectivity and current database counts remain unverified. Prior owner-reported standalone browser confirmation is not evidence of coordinate accuracy or API persistence. Start the existing local services and PostgreSQL, then perform a synthetic request or owner-approved browser GPS check to close these gaps; no credentials should be shared. No E8 database writes or external provider requests were made.

### E8A live verification follow-up — 2026-12-13

The earlier E8 connectivity result was caused by the restricted execution context. Approved local checks connected read-only to `resqnet_db`; the current revision is `d71a6c4f208e`. The database remains at 57 public tables, eight public reference sequences, five accounts, two documents, three chunks and three 2048-dimensional embeddings (pgvector 0.8.6). No disaster, relief request or emergency report exists. Both FastAPI and Streamlit were already listening; FastAPI root/OpenAPI and Streamlit health returned HTTP 200. Do not duplicate-start either listener.

The owner completed an actual Citizen browser GPS consent and incident-location confirmation. The browser reported 178 m accuracy; the app sent the confirmed observation to the local disaster-discovery API, which accepted the timestamped payload and returned the no-active-disaster empty state. No relief/SOS record was submitted. Address-only discovery also returned the expected empty state. Emergency SOS was opened in address-only mode and remained accessible. Volunteer and NGO portals were personally authenticated; both showed no active disasters, Volunteer had no assignments/availability event, and NGO had no eligible support-offer event. These results reflect the zero-disaster DB state, not a failed location match. Exact coordinates were not included in diagnostics or this runbook.

Current `.env.example` keeps external geocoding disabled. Public Nominatim remains off; no external geocoding request occurred. The supported fallback is user-confirmed manual location data.

At the first browser pass, the running Streamlit process predated the manual-field edit. The approved restart and subsequent browser verification are recorded in the E8A immediate UI follow-up below. The permanent DB has no active disaster, and the Citizen profile is incomplete; no permanent operational record was created to force a persistence test.

## E8A immediate UI follow-up — 2026-12-13

The one approved controlled Streamlit restart was completed on 2026-12-13; the restarted service returned HTTP 200. The owner signed in to Citizen again. Browser inspection confirmed State, District, City or town, Area/village/ward/locality, PIN code, and Nearby landmark controls in Active disasters discovery and Emergency SOS. No location was entered, no disaster lookup was submitted, and no SOS or relief request was created. A read-only check confirmed zero disaster events, relief requests, and emergency reports in `resqnet_db`.

E8 is integration verified with outstanding manual acceptance requirements. The Citizen profile remains incomplete, so the separate Relief Requests form was not reached and its rendering remains unverified. No disaster is active in the permanent database; live zone classification is deferred to M2–M4 owner-assisted testing. Durable location persistence is deferred to M4 owner-assisted testing. Do not claim either as passed until verified in the owner-assisted session without creating records in the permanent database unless explicitly authorized.

## E9 — AWS S3 private document storage

Document storage defaults to local filesystem storage for new installations. The owner approved S3 for this installation; root `.env` now selects `RESQNET_DOCUMENT_STORAGE_PROVIDER=s3`. Existing `AWS_DEFAULT_REGION`, `AWS_S3_BUCKET_NAME`, and Boto3 credential-chain settings are used without exposing their values. `.env.example` retains local as a safe clone default and contains placeholders only. Do not send credentials to Streamlit. In EC2, prefer an instance role and temporary credentials over long-lived access keys. Restart the backend from the project `.venv` before relying on the new provider setting.

- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.

E9 live check passed for one synthetic 880-byte PDF: configured Boto3 authentication, upload, metadata/size/encryption verification, retrieval, matching digest and PDF extraction. The object `documents/8f51f558fa1c5b62c64facf091bb5012.pdf` remains in the bucket for owner review because the current IAM policy does not permit deletion. No deletion or IAM change was attempted. In M5E, the owner approved S3 selection; current read-only checks confirmed bucket access and application-adapter retrieval/checksum validation of that existing private synthetic object. No new object was uploaded in M5E. Full application ingestion into PostgreSQL/pgvector was not run because it would create a permanent policy record and the expected policy set is incomplete; use the normal reviewed Administrator workflow after the missing drafts are uploaded.

S3 storage selection and private object access are **VERIFIED**. End-to-end S3-backed RAG ingestion/retrieval remains **PARTIAL** because the expected documents are incomplete and no active eligible policy version exists. Existing local originals remain in place; two are readable through the current adapter, while the archived Common Draft original is outside its configured trusted local root and is refused by the adapter. Do not infer that S3 upload/retrieval alone verifies database ingestion, embedding, retrieval authorization or citations.

### Outstanding M2–M8 manual acceptance items

- Disaster classification and multiple-disaster selection need an approved configured disaster scenario (M2–M4); the permanent database currently has no disaster records.
- Citizen location persistence needs the Citizen profile completed and an owner-approved test context (M4). No permanent test records have been added.
- Volunteer/NGO operational eligibility needs genuinely approved identity evidence and a matching active disaster; MOCK verification does not satisfy this requirement.
- S3-backed RAG ingestion and authorized retrieval need explicit approval to switch from local storage and an authorized isolated data context.
- Preserve the existing human approval gate for allocations and dispatch.
# Manual responder verification (owner-assisted)

SurePass and paid SMS are deferred. Manual verification is an explicit Administrator attestation and must not be described as provider, UIDAI, or SMS verification.

1. The Volunteer or NGO representative signs in to their own account, opens **Digital identity and verification**, selects **MANUAL**, chooses the document type, states the purpose, and gives consent. Do not enter or upload a full Aadhaar number or identity document image.
2. The Administrator opens **Identity verification review**, checks the original qualifying government ID in person, confirms that the holder matches the account, selects the matching evidence type, and records the review. The system stores the submission method, evidence category, reviewer, status and time; it does not store the document copy or number. MOCK records cannot be approved.
3. To attest phone control, the Administrator may use **Record witnessed manual phone verification** only after personally observing control of the exact selected registered device in person, or completing a callback to that number through a separately obtained trusted contact channel. For an NGO, the representative's account phone and the organization's contact phone are separate targets; verify each separately unless they are the same number. This is recorded as `ADMIN_MANUAL_ATTESTATION`, not OTP. Do not record phone numbers, codes or identity details in notes.
4. For an NGO registration decision, the organization must first provide its registration number and authority. The Administrator must inspect the original official registration certificate or independently check an official registry, select the evidence type, confirm the review, and provide a privacy-safe reason. The system stores the evidence type and decision history, not the certificate.
5. Complete the separate Volunteer or NGO profile approval only after the identity, phone, registration (for NGOs), and profile prerequisites are satisfied. The application continues to block operational actions for pending, rejected, on-hold, suspended or otherwise ineligible responders. These manual controls do not create eligibility automatically.

ADMIN review endpoints enforce the existing authenticated ADMIN session requirements, including an MFA-authenticated token and confirmed MFA enrollment. If the original evidence cannot be inspected or a safe phone-control check cannot be completed, leave the record pending/on hold and use the existing external verification route when available.

### M3E NGO testing status

For `RSQ-NGO-000001`, the owner identified the account as development/testing and confirmed official registration evidence is unavailable. Keep the organization registration review and final operational approval pending. Do not enter invented registration details or record a manual registration attestation without inspecting genuine original evidence. The current account may discover the active QA disaster; disaster visibility does not authorize inventory, vehicle, support-offer, or allocation operations.

The NGO Support offers screen was observed with an actionable form despite visible eligibility blockers. Source code now withholds inventory, vehicle, and offer write controls until all backend-reported blockers are cleared; perform a Streamlit reload and verify the controls are absent before considering the UI correction browser-verified. Backend eligibility checks remain mandatory even if the UI is stale.

To test allocation workflows without asserting false real-world eligibility, obtain owner approval for a separately tracked non-production QA database and explicitly labeled `SYNTHETIC_QA_ONLY` fixtures. Exercise the actual APIs and business services there; never present synthetic fixture eligibility as genuine MANUAL/PROVIDER identity, phone or organization registration verification, and never import those records into `resqnet_db`. No such fixture mechanism or database was created for M3E.

### M3F isolated synthetic QA environment

The owner approved `resqnet_qa_db` as the one-time synthetic QA database. It was created after verifying the application `.env` still targets `resqnet_db`; current Alembic migrations were applied to the QA database only. The migrated QA schema is revision `d71a6c4f208e`, with 53 public base tables, eight public reference sequences, pgvector 0.8.6 and `vector(2048)`. The QA DB is retained for M5; do not delete it automatically or copy its fixtures into the permanent database.

Synthetic organizations, responders, disaster, resources, identity/phone provenance, inventory, vehicle and support offers are clearly labeled `SYNTHETIC_QA_ONLY`. They exercise actual FastAPI routes and database persistence, but are not genuine manual/provider verification or production eligibility. In-process test logins used random QA-only password hashes; credentials were not displayed or retained. No background servers were started and root `.env` was not changed.

Post-reload browser verification is complete. After the owner restored the NGO session, the Support offers page showed the eligibility reasons and empty state with no offer form; Inventory and vehicles showed the eligibility reasons and empty states with no write controls. No form was submitted. No background server was started. Genuine registration evidence and phone verification remain missing for the real NGO account, so keep its operational approval pending.

### Phone verification provenance (M3C)

Phone timestamps alone do not establish phone verification. The application derives provenance from an append-only audit action plus the corresponding OTP challenge delivery mode. `MOCK` is test-only and never satisfies genuine Volunteer or NGO operational eligibility; records with unknown or incomplete provenance are `UNVERIFIED`. `MANUAL` means an Administrator recorded a witnessed device-control or trusted-channel callback check. `PROVIDER` means a consumed challenge records provider delivery. These statuses are not interchangeable with identity review.

When an account has MOCK or unknown provenance, the Administrator can still use the manual phone attestation control after performing the stated check. The control is hidden only when the target already has genuine MANUAL or PROVIDER provenance. For NGOs, verify representative and organization contact numbers separately unless they are the same phone. A changed registered phone loses current verification; earlier audit history remains. Never manually alter database status fields. Citizen relief and Emergency SOS remain accessible without identity verification, GPS or an active disaster as already provided by their respective workflows.

### Volunteer availability prerequisites

For disaster-specific availability, the Volunteer profile must have genuine non-MOCK identity review, genuine MANUAL/PROVIDER phone provenance, Administrator profile status `VERIFIED`, operational readiness `READY`, and overall availability `AVAILABLE`. The Administrator records the profile decision only after inspecting the original evidence and required prerequisites. Then the Volunteer sets overall availability to `AVAILABLE` under **Skills and qualifications**, and submits the disaster-specific declaration under **Availability**. This order avoids a circular dependency; do not bypass profile approval or treat a disaster declaration as a substitute for overall availability. The API reports eligibility gaps as a conflict with stable reason codes; role authorization remains independently enforced.

## M4 + E8 Citizen acceptance — 2026-12-14

One owner-approved, synthetic-labeled FOOD request for five packets and one person was submitted through the authenticated Citizen portal for `RSQ-DIS-000001`. The portal returned `RSQ-REQ-000001` (`SUBMITTED`); the confirmed browser GPS location was classified RED under zone configuration version 2 and marked uncertain due to its reported accuracy. An independent Administrator session subsequently fetched and displayed the same request, reference and status. No allocation, dispatch, or notification occurred.

The first request attempt was routed to manual review because the disaster's configured PIN was missing from the form. After the owner confirmed the area fields and authorized use of the configured PIN, the subsequent submission succeeded. A fresh user-initiated GPS reading was confirmed for this request. Exact coordinates are intentionally not recorded here.

A direct read-only database connection timed out; the authenticated application UI/API is the available persistence evidence. Reloading the Citizen page caused that Streamlit tab to require sign-in again, so the Citizen's own post-refresh history view was not inspected. The Administrator request queue did return the request after submission. No duplicate retry or SOS was submitted. GPS denial, timeout, and manual-address fallback remain untested.

A frontend fix now counts all active pre-approval statuses as pending instead of only literal `PENDING`; compilation and diff checks passed, but the existing running view still displayed the pre-rerender metric. Geolocation errors now have distinct safe messages for denied, unavailable and timeout outcomes; those branches remain unverified in a live browser.

**M4 status: PARTIAL** — required normal-request submission achieved as `RSQ-REQ-000001`; direct SQL verification, status-history confirmation, Citizen post-refresh view, duplicate retry and SOS/fallback checks remain. **E8 status: PARTIAL** — fresh browser acquisition, confirmation, reported accuracy and live RED classification verified; permission-denial and manual fallback paths remain. Continue only with the existing databases and accounts; preserve the request for Administrator workflow testing.

## M4A remaining acceptance checks — 2026-12-14

The existing `RSQ-REQ-000001` was visible to a separate authenticated Administrator session after submission, with status `SUBMITTED`; do not submit the Food request again. Initial status-history insertion and the owner-scoped history API are present in source, but this request's history was not fetched live. A full page reload loses Streamlit `st.session_state`, which currently holds access and refresh tokens, so sign-in is required again. This is the current in-memory session design; persistent browser token storage is not implemented.

Duplicate protection was verified by source inspection only: unchanged payload retries reuse an idempotency key, a database unique constraint scopes it to the Citizen, same-payload retries return the original request, and conflicting payloads return HTTP 409. No second/concurrent request was sent. A pure synthetic geometry check passed for moderate accuracy inside a zone (zone retained, uncertainty flag true) and boundary-overlapping accuracy (UNKNOWN). Allocation is deferred to M5 and was not invoked.

GPS denial, address-only fallback/manual-review and Emergency SOS were not exercised live. The source contains distinct safe GPS denial/unavailable/timeout messages and sends coordinate-free manual locations through eligibility review when geographic confirmation is unavailable. No SOS report was created because separate owner approval is required and had not been received.

The pending metric source fix compiles, but was not browser-verified after a rerun. At the end of the review, health checks did not respond and local listener checks reported no process on ports 18000, 18501, or 5432; direct database verification timed out. No application server or database was started or modified. PostgreSQL service status could not be read due service-manager access denial.

**M4A: PARTIAL/BLOCKED pending the owner’s manually started services.** Reuse the existing request and do not create another database. Once services are available, retrieve the Citizen request history and verify the updated pending count; then test denied GPS/manual fallback and perform an SOS test only after action-time approval.

## M4C Administrator request and allocation workflow

For an Administrator:

1. Open **Relief Requests** to inspect the request summary and status history. A request in an eligible submitted/manual-review state can be sent to **AI Supervisor**, moved to **MANUAL_REVIEW** with a reason, or rejected with a reason. These are request-level actions; this page does not directly approve a resource allocation.
2. In **AI Supervisor**, **Run read-only analysis** returns advisory findings only. **Analyze and prepare approval** persists a proposal and pauses the existing LangGraph HITL workflow. Agent execution is conditional; the page must report actual executed/skipped results, not assume all agents ran.
3. In **Human Approvals**, review the persisted proposal and record Approve, Reject or Request revision. Reject/revision applies to the proposal and routes the relief request to manual review. For a classification marked uncertain, an Administrator must explicitly acknowledge reviewing it before approval. Current disaster eligibility and resource/responder checks still run server-side.
4. A managed approval resumes the persistent workflow and transactionally commits the exact validated allocation plan and applicable reservation/assignment records. Review the resulting references and statuses in **Allocations and dispatch**. Do not create a second allocation when one already exists for the approval.
5. Dispatch is a separate Administrator-authorized action in **Allocations and dispatch** and performs its own revalidation. Approval does not dispatch responders.

The generic relief-request status endpoint cannot set `AWAITING_APPROVAL`; only creation of the linked approval workflow may do so. No new request status or database migration was introduced in M4C.

M4C verification remains partial until the existing `resqnet_qa_db` is reachable for database-backed regression checks and an Administrator signs in to visually verify the reloaded Streamlit pages. The request RSQ-REQ-000001 must not be approved, allocated or dispatched during that verification.

### M4D — credential diagnostics and current connectivity

The earlier database URL exposure was caused by a one-off search that included `.env`, printing its matching line. No saved script used that command. Never search/display `.env` values; search source directories only and use variable-name-only presence checks. The checkpoint setup diagnostic now withholds all driver exception text and connection details. Synthetic redaction, compile, and FastAPI import checks passed.

Read-only verification: Windows PostgreSQL service `postgresql-x64-18` is Running/Automatic; port 5432 is listening. The configured credential connected and confirmed both `resqnet_db` and the already-existing `resqnet_qa_db`. No database state changed. The current credential works. The E7B runbook records the prior PostgreSQL password rotation; this review did not retrieve the retired password for a negative-authentication test, so that specific check is not independently repeated here. No rotation of unrelated keys occurred.

FastAPI port 18000 and Streamlit port 18501 were not listening during this check. Live Administrator browser verification is therefore pending owner startup and sign-in. Once authenticated, inspect the M4C pages and pending metric without running analysis or approving, rejecting, allocating, or dispatching `RSQ-REQ-000001`.

M4D browser review found a pending-count discrepancy: Overview showed 0 while Relief Requests showed one open submitted request. `frontend/components/command_center.py` previously counted only `PENDING`; it now counts `SUBMITTED`, `PENDING`, `UNDER_REVIEW`, `PENDING_ANALYSIS`, `MANUAL_REVIEW`, and `AWAITING_APPROVAL`. Synthetic status aggregation and compilation passed. Confirm the updated metric after a fresh Administrator login.

The request page's initial Submit Relief Request tab correctly says submission is Citizen-only; administrator actions are under Request Tracking in source. The current authenticated browser session was lost on navigation back to the landing page, so the Request Tracking actions, AI Supervisor, Human Approvals, Allocation Tracking, and GPS uncertainty warning still need live visual confirmation. No analysis or consequential request action was performed.

### M4D authenticated Admin results

The owner confirmed Administrator login. Browser inspection showed the dashboard Pending Requests count at `1` after the corrected build reloaded (the request was `SUBMITTED`; the earlier count was `0`). In Relief Requests → Request Tracking, `RSQ-REQ-000001` appeared with triage controls for Proceed to AI analysis, Send to manual review, and Reject with a required reason. The Citizen-only submission tab was clearly labeled. No action was submitted.

AI Supervisor showed both read-only analysis and analyze/prepare-approval actions, stated submission does not auto-start agents, and warned that the request’s GPS confidence is uncertain (±158 m) and eligibility will be rechecked. It was not run. The request review details also showed “Address requires review”; the review did not bypass that. Human Approvals had no pending proposal and explained managed execution vs separate dispatch. Allocation Tracking had no allocations and showed no duplicate recovery candidate. No approval, rejection, allocation or dispatch occurred.

PostgreSQL service/listener and direct configured connections to existing `resqnet_db` and `resqnet_qa_db` passed. E7B records the password rotation; current credentials work. Retired-password rejection was not independently tested because the old exposed value was not recovered from conversation. Direct shell health probes were unavailable from this execution context; live authenticated pages loaded API-backed data. M4D remains PARTIAL for that credential-negative test and direct health check. Preserve databases and request; do not proceed to M5 without instruction.

### M4 closure and M5 continuation status — 2026-12-14

The Admin request area fallback was caused by missing `state`, `district`, and `city` fields in `ReliefRequestResponse`. Those fields were added to `app/schemas/relief.py`; the live authenticated page then displayed the persisted locality for `RSQ-REQ-000001`. Its RED classification, SUBMITTED status, and GPS uncertainty remain intact. Do not infer that the location warning is cleared or approve the request without normal revalidation and acknowledgment.

The owner stated the current PostgreSQL password is secured and declined a change. No password was changed. Read-only connections to `resqnet_db` and `resqnet_qa_db` succeeded with the current configuration; old-password rejection remains unverified.

M5 is not accepted. The current NVIDIA embedding client returned valid 2048-dimensional document and query embeddings, but the configured chat model returned a provider HTTP 400 indicating its function is DEGRADED. Keep the existing model configuration unchanged pending owner direction. LangSmith tracing remained false.

The QA database now has the four LangGraph checkpoint tables and synthetic QA-only Administrator/Citizen fixtures plus a disaster-specific volunteer availability declaration. The first API login could not proceed because the temporary synthetic Administrator email domain `.example.test` fails the application's email validation. The in-memory test password is no longer available; no authenticated M5 workflow operation or request was created. To continue, obtain approval to correct only that QA fixture's email to a reserved valid test domain and assign a fresh process-only password, then authenticate via the real login endpoint with a valid synthetic TOTP. Do not change any permanent user or credentials. QA baseline/integrity counts and fixture-only changes are documented in the development checkpoint.

**Eligibility correction for RSQ-REQ-000001:** A read-only call to `disaster_eligibility` returned `MANUAL_REVIEW_REQUIRED` / `UNKNOWN` / uncertain because the submitted GPS timestamp is stale under current freshness rules and classification confidence is not high. The original RED submission snapshot remains historical evidence. The missing city/district/state response fields that caused the generic UI text have been added and the page now shows the area; this UI fix does not clear the current server-side review requirement. Obtain a fresh Citizen location confirmation or use authorized Administrator manual review before proposing consequential action. Do not change status directly.

### M5 owner-controlled continuation — 2026-12-14

Owner chose the live application and existing `resqnet_db` accounts for M5; do not use QA fixtures, inventory, or responders for the permanent request. Current DB connection succeeds, and the owner states its password has already been secured. No credential was changed. The owner-started backend and frontend health endpoints returned HTTP 200.

First, the Citizen must refresh the incident location for `RSQ-REQ-000001` through the supported correction form. Current centralized eligibility is `MANUAL_REVIEW_REQUIRED` / `UNKNOWN` / uncertain because the captured location timestamp is stale, while its original RED snapshot remains historical. The address label fix does not clear this blocker. Revalidate through the service before any Supervisor analysis. If no eligible resources/responders exist, leave a shortage/manual review result. Ask owner approval separately before allocation approval, dispatch, or delivery verification. No M5 consequential operation has yet been executed.

### Citizen location correction widget — 2026-12-14

The correction form keeps its expander open across Streamlit reruns, shows the consent checkbox and confirmation controls after a GPS capture, and uses stable keys plus capture IDs to prevent stale component events from clearing the current confirmation state. Only the Citizen-attested “Use confirmed incident location” payload is passed to the owner-scoped location correction endpoint; the backend revalidates eligibility. The owner completed a fresh location confirmation and save. The Administrator request detail showed the saved/submission zone as RED with approximately 159 m accuracy uncertainty. A subsequent Supervisor analysis revalidated the request as UNKNOWN / MANUAL_REVIEW_REQUIRED because the geographic classification remained unavailable or uncertain despite the administrative area match. Use the Supervisor revalidation as current eligibility evidence; do not treat the detail's RED label as proof of current eligibility or proceed to consequential actions until the authorized review gate is satisfied. The original classification remains historical and is not overwritten.

Latest M5 attempt: read-only analysis executed LOCATION, RESOURCE, VOLUNTEER, ALLOCATION and POLICY, and skipped SHELTER because the request has no shelter/evacuation need. It found no eligible active area-matched food inventory and no matching disaster-available volunteer; quantity mapping and policy evidence also remain unresolved. Current eligibility was UNKNOWN / MANUAL_REVIEW_REQUIRED. The result was NOT_QUANTIFIED and made no reservation. The owner authorized one persistent “Analyze and prepare approval” attempt. It returned HTTP 503, persisted a failed Supervisor run, and put the request into MANUAL_REVIEW. The live status history confirms SUBMITTED followed by the authorized Supervisor failure fallback. Agent Activity shows the run as FAILED but intentionally hides exception details; the root cause of the 503 is unverified. Pending approvals and allocations remain zero. No approval, reservation, assignment, dispatch, or delivery occurred. Do not blindly retry; diagnose the application/provider failure first, then repeat normal eligibility/resource/policy checks. Allocation approval, dispatch and delivery each require separate explicit owner approval.

Verification was live in the Citizen and Administrator browser pages. Python and embedded JavaScript syntax checks and `git diff --check` passed. The current environment could not perform an independent direct SQL read, so use the authenticated application evidence as UI-backed confirmation only. M5 remains PARTIAL/BLOCKED at proposal/HITL creation; the 503 root cause and downstream execution are unverified.

## M5B diagnosis and current blockers — 2026-12-15

Use this section as the current status for `RSQ-REQ-000001`. The previous persistent Supervisor attempt was not repeated. The old run contains no safe category or stage, so its exact 503 cause cannot be reconstructed. Current safe diagnostics now store only an allowlisted failure category, workflow stage, and validated correlation reference. They do not store exception text, prompts, provider payloads, credentials, or citizen details. A future persistent retry requires the owner's separate authorization after the provider issue is addressed.

The configured application chat model is `nvidia/nemotron-3.5-bolt-e4b`. A minimal synthetic call returned HTTP 400. JSON-mode output also failed in the earlier live test. The NVIDIA endpoint responded, but a usable chat completion and structured output were not returned. No authentication or rate-limit status was observed. Leave model and key unchanged. The configured embedding model is `nvidia/nemotron-3.5-embed-1b`; the prior live application-client document and query checks returned finite 2048-dimensional embeddings.

The stored Citizen incident GPS reading is over 18 hours old at the current check. `RESQNET_LOCATION_MAX_AGE_SECONDS` defaults to 900. A read-only deterministic classification returned `UNKNOWN` with `LOCATION_TIMESTAMP_STALE_OR_INVALID`; the persisted RED snapshot remains unchanged. Do not weaken freshness, accuracy, boundary, consent, or disaster rules. Recommended design for owner approval is to enforce age when accepting a new browser fix, then retain that consented incident-location evidence for subsequent eligibility checks. Recompute zone against changed disaster configuration and retain uncertainty/manual review when accuracy overlaps a boundary.

The Volunteer match defect was corrected in `app/services/relief_operations.py`. Existing `Food Distribution` skill text is normalized to `FOOD_DISTRIBUTION`, and the existing `{area: Shamshabad}` availability value matches only an exactly equal persisted request area. A read-only call against `resqnet_db` now returns one Volunteer recommendation without coordinates. Existing verification and assignment-time checks remain intact. FOOD inventory remains unavailable and the matcher still reports required 5, available 0, shortage 5. Category-level `FOOD: 5` has no persisted unit mapping, while the Supervisor's explicit inventory quantity input expects inventory IDs. No inventory was created or reserved.

The NGO remains blocked by pending administrator approval and registration review, plus missing genuine representative-phone and organization-contact-phone proof. It has zero inventory and zero disaster support offers. No bypass or record changes were made.

Both documents remain `UPLOADED`, have no active version, and their completed versions are inactive. Their chunks are Administrator-only and retrieval requires a READY document with an active, completed version and matching applicability. No policy evidence or citations are available until an Administrator completes review and activation through the supported knowledge-base workflow.

`resqnet_db` was used for bounded read-only queries. `resqnet_qa_db` was not accessed. No accounts, operational data, document metadata, embeddings, credentials, or database configuration changed. Do not approve, allocate, dispatch, or retry the persistent Supervisor as part of this diagnostic checkpoint.

## M5C prerequisite status — 2026-12-15

### NVIDIA chat

The current application source uses a shared `OpenAI`-compatible NVIDIA client from `app/core/nvidia_client.py`. It does not currently invoke `init_chat_model`, despite that architecture being described in the request. The installed LangChain provider path was tested without changing production code. Versions are LangChain 1.5.0, LangChain Core 1.8.0, NVIDIA endpoints 1.5.0, LangGraph 1.2.22, and OpenAI 3.51.0. The `nvidia` provider is registered and maps to `ChatNVIDIA`. `langchain-openai` is absent and is not required for this NVIDIA provider path.

Basic LangChain `invoke()`, `with_structured_output()`, tool binding plus invocation, and the current application's synthetic Intake agent call all returned HTTP 400. The LangChain exception wraps a `requests.HTTPError`, now correctly classified by walking a bounded exception-cause chain. Provider payload inspection found no safe error code, type, or parameter label. There was no 401/403, 429, or 5xx. The configured chat model and API key remain unchanged. The integration SDK warns that the configured model is listed in its catalog but has an unknown model type. The warning originates in the installed NVIDIA endpoint library's model catalog, not an environment variable. Since even basic plain invocation fails, changing only JSON mode or tool schema is not supported by the evidence. Preserve the current architecture until the owner approves any model or integration change.

Current app call parameters are temperature and token limits. Intake uses JSON-object response format. Chatbots and RAG use plain messages. No reasoning-specific parameter is sent. The tested LangChain call used temperature 0 and `max_completion_tokens`, yet also received 400. The provider did not supply a safe code that distinguishes unavailable model, unsupported feature, or another request restriction. Chat is therefore BLOCKED pending provider clarification or owner-approved model change. The existing embedding client remains unchanged and the previously verified document/query embeddings remain 2048-dimensional.

### Location revalidation

The 900-second freshness threshold now applies when accepting new GPS captures and location corrections. Existing confirmed incident-location evidence is rechecked against current disaster lifecycle and current zone configuration without treating its age as continuous tracking. Missing/invalid timestamps, future timestamps, insufficient accuracy, boundary overlap, and lack of consent continue to produce safe review outcomes. Responder-proximity logic is unchanged.

Seven synthetic in-memory scenarios passed. A read-only check of the existing permanent request returns RED / ELIGIBLE under the current disaster geometry, with MEDIUM confidence and `uncertain=True`. Its lifecycle remains MANUAL_REVIEW. The M4C administrator acknowledgment for uncertain location remains required for consequential approval. No request or location fields were modified.

### Administrator knowledge-base action

The existing documents are not active policy. They are uploaded candidates with completed, inactive versions and existing embeddings. Navigate as Administrator to **Documents and RAG → Versions and ingestion**. Review each original document and its authority, source, date, applicable disaster type, category, geographic scope, and authorized roles. Confirm the displayed version is complete and its chunk/embedding counts match the existing version. Do not click Process when it is already complete. Activate only a source you personally verify and approve. Then use **Test retrieval** to search for a directly supported policy question and confirm citations resolve to the selected stored version. No document has been activated during this pass.

No permanent Supervisor retry, approval, allocation, dispatch, or delivery occurred. `resqnet_qa_db` was left untouched. No credentials, models, accounts, stored embeddings, or database records were changed.

## M5D + M6 — Current model and knowledge-base state (2026-12-15)

The configured chat model and embedding model remain unchanged. The live NVIDIA catalog did not list the configured Bolt model. `nvidia/nemotron-3.5-lightning-30b-a3b` is the best tested candidate so far: basic invocation, tool calling, and Pydantic validation of tool-call arguments passed using LangChain `init_chat_model(model_provider="nvidia")`. Native `with_structured_output(PydanticModel)` returned HTTP 400; do not claim native structured-output compatibility. Other catalog entries tested included a 9B Nano model and 49B Super 1.5; both returned HTTP 410 despite catalog metadata. The NVIDIA catalog flags for other candidates are documented in `DEVELOPMENT_CHECKPOINT.md`, but they have not all been exercised live.

Production still uses the centralized OpenAI-compatible client; it has not been migrated to LangChain. Before changing models, resolve whether schema-constrained tool-call output is acceptable for the agents that need structured results or repair/verify `with_structured_output`. Before changing the shared client, approve a migration plan that covers Intake, RAG answer generation, chatbots, safe diagnostics, timeout behavior, and structured output. Do not change the `.env` model or application client until approved. The embedding client and stored vectors remain as-is.

Read-only `resqnet_db` inspection found 3 documents, 3 versions, 5 persisted 2048-dimensional embeddings, and no duplicate file hashes. All original files are local and their stored checksums match; `RESQNET_DOCUMENT_STORAGE_PROVIDER` is `local`. S3 is not active. Two prior Admin-only documents are uploaded/inactive with missing source/category/issuer metadata and untagged embeddings. One Common Draft Policy is archived, not active; it has 2 completed chunks with current-model provenance and source locators, but lacks source URL and publication date. Role retrieval returned no hits for ADMIN/CITIZEN/VOLUNTEER/NGO because no eligible version is active and the older vectors lack model provenance. The database snapshot does not contain the four expected role-specific draft documents; only the Common Draft record is present among those drafts.

Do not auto-activate, reprocess, or re-embed these records. Verify the original source, issuing authority, publication/effective/expiry dates, category, applicability, and roles in the Administrator portal. Ask the owner to finish uploading any missing drafts. The archived common draft requires a valid completed version before it can be activated. Once the owner approves specific documents, use the existing Administrator activation workflow; activation does not generate new embeddings. Retrieval uses the persisted vectors and source citations. Duplicate file hashes are rejected by the upload service and unique constraint with HTTP 409.

### M5E current implementation and restart checklist

The approved chat model is `nvidia/nemotron-3.5-lightning-30b-a3b`. Production now uses the centralized cached LangChain `init_chat_model` with `model_provider="nvidia"`; Intake uses a forced schema-only tool call validated as `IntakeResult`, while RAG and chatbots use the same model for text responses. Structured tool calls are validated and never executed as operations. Native `with_structured_output()` remains incompatible (HTTP 400). The embedding model/client remains unchanged. The model, retry, privacy, and source-url validation results are recorded under M5E in the development checkpoint.

- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.

**Runtime correction required before browser acceptance:** the current listeners on ports 18000 and 18501 were found under system Python 3.12 instead of `<project-root>\.venv`; that interpreter cannot freshly import the app because required packages are missing. The HTTP 200 landing pages may be stale and do not verify M5E. In Cursor, stop each existing service in its own terminal with Ctrl+C, then start both from the project virtual environment:

```powershell
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 18000
```

```powershell
.\.venv\Scripts\Activate.ps1
streamlit run frontend/app.py --server.port 18501
```

Do not start duplicate listeners. After restart, verify that the Administrator Documents and RAG page displays the same database state. Do not activate, restore, or reprocess a document until the owner has reviewed the exact source/version metadata and approved the specific action. M5E browser assistant checks require the owner to sign in to each applicable role; do not bypass portal authorization. Persistent Supervisor execution remains prohibited until the owner separately authorizes one controlled attempt.

## M6B — Recovery verification update (2026-12-15)

At the M6B check, ports 18000 and 18501 were not listening. Root `.env` still targets `resqnet_db`, uses the approved Lightning chat model and existing Nemotron embedding model, and selects S3 for new uploads. Start each service from the project `.venv` before browser/API acceptance; do not use a stale interpreter or duplicate listener. `resqnet_qa_db` remains untouched.

The shared application NVIDIA client passed one synthetic chat request under approved local network access. This was not a call through a running FastAPI process. Read-only `resqnet_db` checks found 3 documents, 3 versions, 0 active versions, 5 chunks and 5 2048-dimensional embeddings; all ingestion jobs are COMPLETED. The expected Citizen, Volunteer and NGO policy records are absent, and the database contains no matching ingestion jobs or document audit events. The available database evidence cannot determine why prior upload attempts appeared successful. Recheck only after the Administrator portal is served by the confirmed `.venv` process connected to `resqnet_db`.

All existing document versions reference local storage. S3 is configured for subsequent uploads, and a read-only application-adapter retrieval of the existing synthetic E9 object passed checksum validation; no M6B S3 upload occurred. For any newly reviewed policies, upload through the authenticated Administrator Knowledge Base only after verifying the process and database target, then inspect ingestion/job status, vector provenance, citations, role permissions and active-version state. Never activate without owner review.

The archived Common Draft original is referenced at `<project-root>\uploads\documents\5f86a3024379f4511fc1251f99e0251a.pdf`, within the trusted root. It exists, but its file-level NTFS ACL has no access entries; application retrieval and direct reads fail safely. Do not weaken path validation. The current service has no archived-document restore operation, rejects new versions for archived records, and blocks identical file hashes. Preserve the file and record. Recovery needs an explicitly reviewed restore path or a legitimately revised source with a new digest; no recovery or ACL change was attempted. This finding supersedes the earlier M5E note that categorized the path as outside the trusted root.

M6B status is **PARTIAL/BLOCKED**: database/configuration and synthetic NVIDIA/S3 checks passed, while live server verification, fresh policy uploads, activation, role-filtered retrieval and citations remain outstanding. No documents, embeddings, database rows, or credentials were modified.

## M6C — Current recovery and owner actions (2026-12-15)

Owner-side TCP checks indicated ports 18000 and 18501 are reachable, while the Codex execution environment could not connect to localhost and had no ResQNet browser tab. Do not restart services based on this isolated visibility difference. The actual app processes cannot yet be verified from this execution environment.

- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.

The application has no endpoint or UI action to unarchive/restore this document. It is not currently activatable because its version status is ARCHIVED. The old file’s hash also prevents identical-byte re-upload. To recover this exact version, implement an Administrator/MFA-gated restore-to-review operation that verifies the original checksum and leaves it inactive, or have the owner provide a genuinely revised policy document with a new checksum. Do not manually change database status or alter the document merely to evade duplicate detection. No restore or activation occurred.

Database verification remains: 3 documents/versions, zero active, 5 chunks and 5 vectors with dimension 2048. The two Admin-only documents lack category, issuer, and embedding-model provenance. The archived Common Draft has current embedding-model provenance on its chunks, but no active version; its issuer is an internal draft label and source/publication metadata is absent. All three database originals reference local storage. Only the 880-byte synthetic E9 object exists in the S3 `documents/` prefix. The root configuration selects S3 for future uploads.

The three role-specific policies remain absent from the permanent catalog, with no matching jobs or document audit entries. The evidence does not identify why their previous attempted uploads did not persist. Once the owner opens the authenticated Administrator Knowledge Base in the existing browser, upload the missing reviewed Citizen, Volunteer, and NGO policies through the normal S3-backed upload form, then process each using the normal ingestion action. Verify job completion, vector dimensions/provenance, metadata and roles before any activation. Activation, RAG citations, and policy retrieval remain blocked until an authorized reviewed active version exists. Do not activate the incomplete legacy Admin-only documents.

Synthetic non-mutating LLM checks: shared chat client passed; one direct chatbot answer path completed (one separate safe fallback also occurred); one direct Intake Agent invocation returned `STRUCTURED_OUTPUT_FAILURE` (an earlier synthetic test had passed). Treat Intake live tool-output behavior as intermittent and unaccepted. No persistent conversation or Supervisor workflow was created. Direct retrieval returned zero hits for all four roles because no active versions exist. `resqnet_qa_db` was untouched.

M6C is **PARTIAL/BLOCKED** pending authenticated browser upload/processing of the three missing policies, an owner-approved archived-document recovery choice, document review/metadata completeness, activation, retrieval/citation verification, and stable live-service acceptance. No service restart, new upload, activation, document/embedding/database change, or credential change occurred in this phase.

## M6D — Archived Common Draft recovery and policy upload steps — 2026-12-15

- Owner-verified backup evidence is retained privately outside the repository; local names, paths, sizes and checksums are omitted.

For each missing role policy, upload one file at a time because the upload form applies one role list to every selected file:

1. Open **Documents and RAG → Upload policies** and select the reviewed PDF/DOCX.
2. Set type to `POLICY`; set access to `PUBLIC_POLICY` when the content is intended as public guidance.
3. Enter the actual document category and issuer. Use only factual descriptions. Leave source URL blank for an internal ResQNet draft; if the source document names an official HTTPS URL, enter that exact URL.
4. Enter publication, effective and expiry dates only if they are stated by the source; leave absent dates blank. Expiry must be later than effective date.
5. Select its actual language, applicability scope, applicable state/district/locality, and disaster types.
6. Set roles exactly: Citizen document `CITIZEN` + `ADMIN`; Volunteer document `VOLUNTEER` + `ADMIN`; NGO document `NGO` + `ADMIN`.
7. Click **Upload files as review candidates**. Verify success and do not activate yet.
8. In **Versions and ingestion**, select the new version and click **Process selected document** once. Wait for the job to complete. Check chunks, embedded count, 2048 dimensions, embedding-model provenance, S3 storage reference and role metadata.
9. Review the source, content, issuer, category, applicability and dates before clicking **Activate this validated version**. Activation is separate and should occur only after review.
10. Test policy retrieval as Admin and the intended role; verify citations point to the actual stored document/version/chunk. A zero-result or missing citation is not a pass.

Current records before owner actions: Common Draft remains archived, the two legacy Admin-only records remain inactive, and the three role-specific policies are absent. The Common original ACL is corrected and the application storage adapter checksum read passed. The S3 prefix currently contains only the existing synthetic test object; no policy upload to S3 has yet been verified. After the owner completes restore/uploads/activation in the running portal, do read-only queries to verify rows, job state, S3 references/checksums, vector count/dimension/provenance, active pointers, role-filtered retrieval and citations.

Intake tool-output correction: the old implementation required all Pydantic-defaulted properties and intermittently received a string such as a spoken count where JSON integer was required. The schema now requests only `assistance_required` (required array) and optional positive-integer `people_count`; location, priority and missing-information fields are backend-owned. The system prompt clarifies household count versus people count. One format-only retry is allowed after invalid output; no invalid or extra-field response is accepted. Three live synthetic cases passed after the correction; an in-memory negative suite confirms invalid types, extra fields, wrong tools and repeated invalid output still fail closed. Deterministic priority remains authoritative.

M6D code verification passed: compile, dependency check, FastAPI/OpenAPI path and bearer-auth presence, in-memory restore success/rejection cases without a database commit, and live synthetic Intake 3/3. No schema migration, persistent database write, upload, activation, QA database access, or Supervisor retry occurred. The Common Draft will remain archived until the owner performs its UI restore action.

## M6E policy verification and owner action — 2026-12-15

Latest read-only `resqnet_db` check (revision `d71a6c4f208e`; QA database untouched): 6 documents/versions, 11 chunks and 11 non-null 2048-dimensional vectors. Four ingestion jobs are completed; no duplicate document hashes were found. Three role-specific owner uploads are active and `READY`, `INTERNAL`, checksum-verified, S3-backed and have current embedding-model provenance. Role grants are CITIZEN+ADMIN, VOLUNTEER+ADMIN and NGO+ADMIN respectively. The S3 `documents/` prefix has four objects (84,062 bytes total), including the three policy originals and the previously approved synthetic object. No storage changes occurred in this check.

CITIZEN, VOLUNTEER and NGO synthetic retrieval questions returned their own authorized active policy only; ADMIN returned all three. Three direct cross-role document retrieval attempts were denied. Returned source citations referenced actual version metadata and `page:1` locators. One synthetic answer-generation call completed with evidence; a policy excerpt was sent to the configured NVIDIA provider as part of that answer operation. A separate in-memory empty-retrieval fallback check produced no citations and required human review, without invoking the model. Retrieval is not a full multilingual or production relevance benchmark. The NVIDIA embeddings library emitted its known non-fatal unknown-catalog-type warning; calls succeeded.

Common Draft is correctly tagged `PUBLIC_POLICY` for all four roles and has two complete, provenance-verified 2048-dimensional vectors and a checksum-verified local original, but remains archived. No restore audit exists. To make it available, sign in as ADMIN, open **Documents and RAG → Versions and ingestion**, select **ResQNet_Common_Draft_Policy** and its archived version, click **Restore latest version for review**, confirm the success message, inspect metadata and source, then separately select **Activate this validated version** only after your review. Restore does not activate or re-embed. Do not repeat the upload. After activation, request a read-only verification of active pointer/status and test Common+role-specific retrieval for each role.

Do not activate the two legacy ADMIN-only drafts: their chunk embedding provenance is missing and they lack reviewed policy metadata. No documents were restored or activated in this phase. M6 remains **PARTIAL** pending owner-directed Common Draft review/activation and follow-up four-role retrieval. No Supervisor execution was attempted.

### Retrieval relevance defect found in M6E

A synthetic unrelated query initially returned a policy chunk because the code compared the configured threshold to raw semantic similarity even though its final combined score was below threshold. `app/services/retrieval_service.py` now also filters on the final combined score. Live synthetic retests passed: relevant questions returned the correct role-specific active policy for Citizen, Volunteer and NGO, while Admin received all three active role policies; an unrelated query returned zero chunks and the no-evidence answer path returned no citations and required human review. No policy text was used in that no-evidence answer path. Compile and diff checks passed. This does not replace a broad relevance benchmark.

## M6F — Restore control fix and Common Draft review

On the live authenticated Administrator page, the Common Draft and archived version were visible, but the restore button was missing. Root cause: the document-list response schema omitted `document_status`, while the frontend gated the button on that missing field. The schema now exposes `document_status`; the UI also safely falls back to an archived, inactive version status only when document status is absent. After reloading the page, the correct restore action was visible for the archived Common version.

The owner-authorized UI restore completed. Read-only verification confirms Common is `UPLOADED`, its existing version is `COMPLETED` but inactive, with no active pointer. It retains `PUBLIC_POLICY`, all four role permissions, both original 2048-dimensional embeddings and current model provenance, a verified original checksum, and one restore audit event. No re-embedding or service restart occurred.

Review findings before activation: the one-page source explicitly says “SYNTHETIC QA ONLY,” “Not official guidance,” and “Pending owner review.” It includes a QA marker `COMMON-27`, has an internal-draft issuer and no official source URL/publication/effective date, while metadata makes it a national `PUBLIC_POLICY` for all four roles. Do not treat its marker as an emergency code or this draft as an official SOP. Activation will expose it to all permitted chatbot roles. Keep it inactive until the owner explicitly approves activation in this form or supplies a reviewed replacement. Once activated, run read-only Common-plus-role retrieval/citation checks for all roles. M6 remains **PARTIAL**; M5 analysis is deferred until M6 acceptance, and the persistent Supervisor remains unauthorized.

## M6F — Technical acceptance passed; Common content held

Owner decision: keep `ResQNet_Common_Draft_Policy` inactive pending revision. Its state is restored to review (`UPLOADED` document, `COMPLETED` inactive version, no active pointer). Do not activate this synthetic QA-only text or present it as official guidance.

Nine non-persistent retrieval checks passed. The real inactive Common Draft is excluded for all four roles. A temporary active shared-policy fixture was retrieved by CITIZEN, VOLUNTEER, NGO and ADMIN; a temporary VOLUNTEER-only fixture was denied to CITIZEN. Fixture excerpts and source metadata preserved the `SYNTHETIC_QA_ONLY` and `Not official guidance` labels. Temporary PostgreSQL tables and rows were rolled back; permanent policies, vectors and metadata were untouched, and the QA database was not accessed.

M6 technical acceptance: **PASS**. Common policy content revision/review is a deployment limitation. After revised content is approved, upload/process/restore as appropriate and test it before activation. M5 non-mutating Supervisor analysis is pending an authenticated Administrator session; no persistent proposal/workflow has been authorized.

## M6F completion / M5 read-only analysis — 2026-12-15

Common Draft remains restored but inactive by owner choice. The 9/9 isolated retrieval suite verified inactive exclusion, authorized shared retrieval for all four roles, Volunteer-only denial to Citizen, and persistent QA-only labels. M6 **technical acceptance: PASS**. Do not activate this synthetic, non-official draft. A revised and owner-approved common policy remains a deployment content prerequisite.

The Administrator ran the non-mutating **Run read-only analysis** for `RSQ-REQ-000001`. It reported LOCATION, RESOURCE, VOLUNTEER, ALLOCATION, POLICY executed and SHELTER skipped as irrelevant. Location was shown RED / ELIGIBLE with uncertainty preserved. No eligible FOOD inventory was found (0 available); the five-packet quantity mapping remained unresolved and the output stayed NOT_QUANTIFIED / pending human review. No resource was invented. No approval, reservation, allocation, assignment, dispatch, or delivery was performed, and no persistent Supervisor workflow was started.

A local read-only retrieval-service call for the request context returned three active policy sources after the GENERAL-category filter fix. The Supervisor UI still reported missing `policy_evidence` on its subsequent read-only result. Treat the discrepancy as unresolved; the service call does not establish that the live Supervisor policy node received citations. Also, the UI shortage table leaves requested/shortage values blank even though the unresolved list retains FOOD quantity 5. This is incomplete proposal reporting, not a valid quantified “5 required / 0 available” result.

A bounded read-only SQLAlchemy check could not connect from this execution environment and was stopped without changing data. Post-analysis SQL counts and persistence were not independently confirmed; do not infer them from the pre-analysis dashboard. `resqnet_qa_db` was not accessed. M5 remains **PARTIAL**. Diagnose the live policy path, fix deterministic FOOD unit mapping/proposal completeness, and verify durable state before asking for separate authorization to run one persistent Supervisor workflow. Do not approve, reserve, allocate, dispatch, or deliver without the required explicit approvals.

## M5F — Supervisor evidence and shortage correction — 2026-12-15

The prior missing policy evidence was caused by retrieval's exact category metadata predicate excluding reviewed active role-policy versions categorized `GENERAL` for the persisted FOOD request. The filter now accepts null, `GENERAL`, or exact request category while retaining role authorization, active/completed version, disaster/area/date/model-provenance and final relevance rules. Live Administrator Supervisor output subsequently displayed three citations from the active Citizen, NGO and Volunteer policy versions with version and page locators. The Policy Agent structured result retains `sources`; the Supervisor retains the result and copies citations to allocation; the UI reads `policy.sources` with allocation citation fallback. The Common Draft remains inactive and was not included. These internal ResQNet sources are not external government policy and must not be labelled official government guidance.

The Citizen form persists FOOD quantity as `resource_requirements={"FOOD": 5}` and the matching note `"5 food packets"` in `urgent_requirements`. Previously Resource emitted 0 available but omitted requested/shortage values when no eligible offer existed; Allocation recorded only unresolved mapping text; the UI preferred the incomplete Resource list and hid richer allocation details. The Resource and Allocation agents now emit category-level shortage details, with `packets` only when the same persisted quantity is explicitly present in the food-packets note. Zero-stock candidates cannot become invalid zero-quantity proposals. The Supervisor UI merges both shortage sources, shows requested assistance and allocation readiness. If unit/quantity evidence is absent, it stays unknown rather than inferred.

Focused synthetic checks passed for 5/0/5 packets, zero-stock candidate safety, 5/2/3 partial shortage, unknown unit, missing quantity, Resource Agent shortage mapping and a mocked in-memory Supervisor graph preserving citations, uncertain RED/ELIGIBLE location, Volunteer recommendation, irrelevant SHELTER skip, and no allocation/reservation. Compilation and diff checks passed. No production record changed and no model call, proposal, approval or allocation occurred in these tests.

Live browser evidence before refresh showed the existing request, actual agent routing, three policy citations, RED/ELIGIBLE with uncertainty, and zero eligible FOOD stock. After reauthentication following refresh, the updated Supervisor form loaded; no new read-only run was submitted and the updated shortage rows were not observed live. The direct localhost database check timed out on IPv6 and IPv4 with a five-second connection bound. Request history, agent-run, approval, allocation, reservation and assignment SQL counts could not be verified. Dashboard showed one request, one prior recorded agent run, zero pending approvals and zero allocations, but this is not post-run database proof. `resqnet_qa_db` remains untouched.

M5F status is **PARTIAL** until a fresh live result shows the corrected shortage rendering and read-only database access verifies current records. No persistent Supervisor workflow was started. Request explicit owner authorization before any persistent proposal attempt; allocation approval, dispatch and delivery need their own approvals.

## M5G — Fresh live read-only Supervisor result — 2026-12-15

One actual authenticated **Run read-only analysis** was performed for `RSQ-REQ-000001`. The result showed LOCATION, RESOURCE, VOLUNTEER, ALLOCATION and POLICY executed; SHELTER skipped; RED / ELIGIBLE with uncertainty retained; a Volunteer recommendation selected; FOOD 5 packets requested, 0 available, shortage 5 packets; and insufficient resources. Three active internal role-policy citations appeared with version and `page:1` locators. No inventory recommendation was returned. The Common Draft stayed inactive. The persistent **Analyze and prepare approval** action was not clicked.

The `/ai/supervisor/analyze` endpoint has no write/commit path; it runs analysis and returns the result. Before/after page metrics remained one request and one recorded AgentRun. The page previously showed zero pending approvals and allocations. No approval, reservation, allocation, assignment, notification, status change, or persistent checkpoint was created by this action. Direct SQL after-counts were unavailable, so this is source/UI evidence rather than durable database verification.

The authoritative matcher excludes organizations unless `organization_operationally_eligible` passes, and then checks active disaster offers, availability period, area, category, and stock. The current result did not expose organization-level reasons. `frontend/pages/05_AI_Supervisor.py` now has an NGO eligibility panel based only on actual returned candidates and an explicit empty-match message. The currently running page was not rerun after this frontend edit, so that panel still needs live verification; no server restart occurred.

A bounded project-venv SQLAlchemy connection timed out to localhost PostgreSQL. The live browser/FastAPI call successfully retrieved request and policy data and returned current database-backed matching results, which favors an execution-environment networking restriction over a general database outage, but does not prove it. No service, firewall, credential or database was changed. Windows service inspection was unavailable due execution permissions. `resqnet_qa_db` remains untouched.

Use the read-only count query in the M5G checkpoint from DBeaver connected to `resqnet_db` or locally in Cursor; it reports request/status history, agent runs, approvals, allocations, reservations and assignments. It is an after-check only; no SQL before snapshot was possible here.

**Status: PARTIAL.** Live read-only Supervisor result passed its shortage/location/Volunteer/citation/SHELTER requirements. Do not authorize a persistent proposal yet: obtain local SQL count evidence and verify the refreshed NGO eligibility panel first. No approval, allocation, reservation, assignment, or dispatch occurred.

## M5H — Persistent attempt withheld for zero eligible stock — 2026-12-15

Owner-provided DBeaver baseline before execution: `resqnet_db`, one request, history `SUBMITTED -> MANUAL_REVIEW`, one prior AgentRun, zero approvals, allocations, reservations and assignments. No direct SQL connection was available to this execution environment.

The refreshed Administrator result was verified live after read-only analysis: FOOD 5 packets requested, 0 available, shortage 5 packets; insufficient-resource readiness; RED / ELIGIBLE with uncertainty; existing Volunteer selected; three active internal policy citations; SHELTER skipped; and no verified, operationally eligible NGO offer matched disaster/area/category/time/stock. Common Draft remained inactive. UI counters remained one request and one recorded AgentRun.

A confirmed proposal safety bug was fixed in `app/api/routes/supervisor.py`: a Volunteer-only match previously bypassed the no-action guard even with unavailable requested resources, potentially creating an approval without FOOD. `_has_actionable_recommendation` now blocks an approval when fulfillment is UNAVAILABLE and no positive resource, shelter or eligible selected vehicle makes the plan actionable. Focused synthetic guard cases, compilation and diff checks passed. The live persistent path was not exercised.

The authorized persistent attempt was **not** executed because its precondition failed: the actual request has no eligible FOOD stock and the owner instructed not to force an approval proposal. No persistent checkpoint, approval, reservation, allocation, assignment, dispatch or delivery was created. `resqnet_qa_db` was untouched. M5 persistent/HITL acceptance remains **BLOCKED** until legitimate eligible resources exist and a read-only reanalysis confirms an actionable plan. Do not create artificial inventory. Request authorization for a persistent attempt only after that condition is met.

## M7 role assistants — verification status (2026-12-15)

All four authenticated role dashboards exposed their matching assistants. Reused live evidence: Citizen emergency assistance gave deterministic 112 guidance and Hindi output was observed; role-policy citations label the Common Draft as internal synthetic QA content, not official guidance; Volunteer privileged-action wording was refused; and NGO status/operation responses remained read-only and limited to the signed-in organization. No write, allocation, approval, or dispatch tool is available to the assistant.

The live Administrator Copilot initially repeated internal evidence-field names in a no-evidence answer. `app/services/chatbot_service.py` now rejects internal evidence placeholders and falls back to the existing safe response. A focused provider-stub assertion and one live Administrator retest passed. Keep the pre-fix message as historical QA evidence; do not delete it automatically. The current role conversation history visibly retains its turns.

Synthetic routing assertions passed for GENERAL, RAG, OPERATIONAL, HYBRID, EMERGENCY, RESTRICTED and CLARIFICATION; Telugu and Hindi script detection passed. Targeted compilation, nine-agent/FastAPI imports, mapper configuration, `pip check`, and `git diff --check` passed. No test or fixture directory was recreated. M7 remains **PARTIAL**: no live cross-account denial or SQL conversation-ownership check was performed; Admin populated-data/policy answers were not tested; Telugu and mixed Telugu-English answer quality was rate-limited after the language correction. Do not claim M7 complete or proceed to M8 until these gaps are checked. The Common Draft remains inactive. Persistent Supervisor/HITL execution remains blocked by the genuine FOOD shortage in M5H.

## M7A — conversation and assistant verification follow-up

Use only `resqnet_db`. Do not inspect message contents for ownership verification. The ORM names are `ChatConversation` (`chat_conversations`: `id`, `user_id`, `role_scope`, `organization_id`, `title`, `language`, timestamps) and `ChatMessage` (`chat_messages`: `id`, `conversation_id`, `sender_type`, `content`, `source_metadata`, `turn_id`, status/language/route, timestamps). `ChatMessage.conversation_id` is a non-null FK. List/read/delete routes scope to the authenticated account and role; NGO routes also scope/check organization ownership.

If the local execution cannot reach PostgreSQL, run these read-only checks in DBeaver connected to `resqnet_db`:

```sql
SELECT current_database() AS database_name,
       c.role_scope,
       COUNT(DISTINCT c.id) AS conversation_count,
       COUNT(DISTINCT c.user_id) AS owner_count,
       COUNT(m.id) AS message_count
FROM public.chat_conversations AS c
LEFT JOIN public.chat_messages AS m ON m.conversation_id = c.id
GROUP BY c.role_scope
ORDER BY c.role_scope;

SELECT COUNT(*) AS orphan_message_count
FROM public.chat_messages AS m
LEFT JOIN public.chat_conversations AS c ON c.id = m.conversation_id
WHERE c.id IS NULL;

SELECT COUNT(*) AS role_scope_mismatch_count
FROM public.chat_conversations AS c
JOIN public.users AS u ON u.id = c.user_id
WHERE CASE WHEN UPPER(u.role) IN ('NGO', 'ORGANIZATION') THEN 'NGO'
           ELSE UPPER(u.role) END <> UPPER(c.role_scope);

SELECT COUNT(*) AS ngo_conversations_without_organization
FROM public.chat_conversations
WHERE UPPER(role_scope) = 'NGO' AND organization_id IS NULL;
```

These queries return counts and role labels only. Do not select `content`, titles, user IDs, email addresses, phone numbers, or message metadata. To check logout/login persistence, compare the same aggregate counts before and after the owner signs out and back into the same role; do not delete conversations.

M7A browser summary: Admin live checks confirmed one active disaster, the existing MANUAL_REVIEW request and current FOOD 5/0/5 shortage, and baseline Volunteer/NGO eligibility. Citizen Telugu, mixed romanized Telugu-English and Hindi request-status answers were live and accurate. Volunteer own availability now has a direct safe summary; cross-role request prompts in Citizen/Volunteer/NGO were refused without data. The revised Admin overall summary hit the normal chat rate limit and remains unverified. Do not disable or weaken limits. No records, approvals, allocations or conversations were deleted or changed.

**M7 remains PARTIAL** pending the owner’s read-only DBeaver aggregates, live cross-account conversation API denial, and a post-rate-limit live check of the revised Admin response summary. No M8 work is authorized or started.

## M7B — final AI assistant acceptance follow-up — 2026-12-16

One fresh Administrator Copilot prompt was submitted in the authenticated browser. The deterministic operational summary returned one active disaster, `RSQ-REQ-000001` in `MANUAL_REVIEW`, FOOD 5 packets required / 0 eligible available / 5 shortage, one eligible Volunteer, and zero eligible NGOs with one pending requirement. It clearly labels responder counts as baseline profile eligibility rather than disaster-specific offers or assignments. The verified-account panel showed the request status, MEDIUM priority, RED zone and uncertainty flag. This answer matched the deterministic formatter in `app/services/chatbot_service.py`; it was not counted as a model-generated answer. No operational action occurred.

Administrator logout/login was completed with owner-entered MFA. After reopening AI Copilot, the existing conversation and new summary turn remained visible, passing browser-level history persistence. No chat was deleted.

Cross-account API denial was not live-tested. Source inspection confirms `_owned_conversation` scopes by ID, authenticated user, normalized role and (for NGOs) organization; message reads use the owned conversation. M7A synthetic filter checks were 4/4. A real foreign-conversation ID and API bearer are not available in the Streamlit browser context without exposing/retrieving server-side authentication material; therefore this is source/synthetic evidence only.

No database connectivity/network diagnostic was repeated. To finish the four read-only database checks, run the SQL block in the M7A section above in DBeaver against `resqnet_db` and return only aggregate counts and role labels. The checks cover owner/message counts by role, orphan messages, role-scope mismatches and NGO organization ownership. Do not select message contents or user identifiers.

**M7B status: PARTIAL.** The fresh Admin summary and browser logout/login persistence passed. DBeaver aggregates and live authenticated foreign-conversation denial remain unverified. No M8 work has started; `resqnet_qa_db` remains untouched.

## M7C — owner database aggregates and authenticated API authorization — 2026-12-16

Owner-verified results for the four M7A queries on `resqnet_db`: ADMIN 1 conversation / 1 owner / 22 messages; CITIZEN 1 / 1 / 26; NGO 1 / 1 / 10; VOLUNTEER 1 / 1 / 10; total 4 conversations / 4 owners / 68 messages; 0 orphan messages; 0 role-scope mismatches; 0 NGO conversations without organization association. No message contents were selected and no connectivity diagnostics were repeated.

The owner completed the temporary authenticated API check. Citizen → NGO, Volunteer → Citizen, NGO → Citizen, and Administrator → Citizen detail requests each returned privacy-preserving HTTP 404 responses with response bodies suppressed. All four roles authenticated, retrieved only their own conversation list, and logged out successfully (HTTP 200). The route guard is source-verified to filter by conversation ID, authenticated user and role; NGO ownership also checks organization association. The helper was removed after the checks. No conversation or operational data changed; only ordinary authentication sessions were created and then revoked.

**M7C: PASS. M7 technical acceptance: PASS.** Owner-provided SQL aggregates also passed: 4 conversations, 4 owners, 68 messages; zero orphans, role-scope mismatches, or NGO conversations missing organization association. Keep the Common Draft inactive; `resqnet_qa_db` remains untouched. The M7B operational summary used the deterministic formatter and does not establish model-generated operational-answer quality. Existing language/model quality limitations remain separately documented. M8 is ready for a separate owner instruction; it has not started.

## M8 — final application acceptance — 2026-12-16

### Evidence reused

- M7C technical acceptance remains **PASS**: all four roles authenticated; Admin MFA was used; foreign-conversation requests returned privacy-preserving HTTP 404; logout returned HTTP 200; owner-verified aggregates showed 4 conversations, 4 owners, 68 messages, no orphans, no role-scope mismatches, and no NGO ownership gaps.
- M6 technical acceptance remains **PASS**. The three reviewed role policies are active. The Common Draft is restored but remains inactive and is not official guidance.
- M5 read-only Supervisor analysis verified FOOD 5 packets required / 0 available / 5 shortage, location uncertainty, policy citations, existing Volunteer recommendation, NGO ineligibility and irrelevant SHELTER skip. Persistent HITL/allocation execution remains **BLOCKED** by genuine zero eligible stock. No consequential action was attempted in M8.
- M4 reused the existing `RSQ-REQ-000001`; no duplicate request was created. M3 Volunteer availability evidence is reused. NGO verification remains blocked on authentic registration evidence.

### Live M8 checks and corrections

The authenticated Administrator dashboard showed one active disaster, one request/pending request, one Volunteer marked available, zero available resources, vehicles, shelters, pending approvals, or allocations. `RSQ-REQ-000001` appeared in `MANUAL_REVIEW`; the detail showed FOOD quantity 5, RED submission snapshot subject to revalidation, GPS uncertainty (about 159 m reported accuracy), saved area, and status history from `SUBMITTED` to `MANUAL_REVIEW`. No action was submitted.

Two UI defects were corrected without changing database records:

1. The request table's database/API headers were replaced with readable labels. The owner-authenticated browser showed “Request reference,” “Assistance category,” “People affected,” “Priority,” and “Current status.” **Live retest PASS.**
2. A legacy stored Copilot message leaked internal field placeholders. The frontend now replaces such a message with a generic safe response at render time. After the owner restarted Streamlit only, the Administrator Copilot history showed the safe response; no internal placeholders were visible. The stored conversation was preserved. **Live retest PASS.**

A full browser reload returned to the Citizen sign-in page because the front-end credentials live in Streamlit session state and a new Streamlit browser session requires sign-in. This is not evidence that the backend session expired. Logout and role isolation reuse M7C results; access-token wall-clock expiry was not forced. No services were started or stopped by this review. A direct three-second FastAPI root probe from the execution shell timed out, while the authenticated frontend loaded API-backed data; no repeated network diagnostics were run.

### Focused non-destructive regression

`compileall app frontend`, changed-file `py_compile`, frontend component/API imports, FastAPI import/OpenAPI (28 routes), SQLAlchemy mapper configuration, nine agent/workflow imports, `pip check`, `alembic heads` (single local head `d71a6c4f208e`), placeholder redaction behavior, and `git diff --check` passed. Existing LF/CRLF warnings were reported by Git. No archived destructive tests were run or restored to the active workspace.

### Deferred checks and status

**M8: PARTIAL.** The required exact viewport checks at 1440×900, 768×1024 and 390×844 were not available through the current browser-control surface; a narrow embedded view displayed stacked metrics and no visible horizontal overflow but is not a device-size pass. No persistent SOS was created. Address-only SOS without GPS/disaster is source-verified, not live-submitted. SOS tracking, duplicate/idempotency retry, GPS permission denial/manual fallback, delivery tracking, and empty Volunteer assignment / NGO operational views remain untested in this pass. The backend host probe from the execution shell timed out; live application data loaded through the authenticated frontend. No database query or write was performed in M8, and `resqnet_qa_db` was untouched.

### Consolidated readiness

M7 **PASS**; M6 technical **PASS** with Common policy content approval outstanding; M5 persistent HITL **BLOCKED** by genuine resource shortage; M3 **PARTIAL** because real NGO registration evidence is unavailable; M4/E8 retain the listed manual checks; M8 **PARTIAL**. Batch 11 is not ready for public deployment or Batch 12. Do not start Batch 12 without a separate instruction. No deployment, database cleanup or GitHub push occurred.

## M8A — remaining acceptance evidence and owner actions — 2026-12-16

### Completed safely

- Isolated in-memory test: address-only SOS without GPS, selected disaster or verified identity passed through the current schema and actual endpoint function. Its fake database session did not connect to PostgreSQL; commit was intercepted as an in-memory no-op. No persistent SOS or audit record was created.
- Isolated ownership check: the current `/emergency-reports/me` handler returned the synthetic reporter's record and filtered a second reporter's record.
- Isolated location checks: unconfirmed GPS, incomplete coordinate pair, invalid coordinates and excessive accuracy were rejected; confirmed point metadata was preserved. Browser permission-denial wording and manual address fallback are source-verified; no live permission denial was induced.
- Isolated retry checks: same idempotency key digest remains stable, same payload digest matches, changed payload digest does not match. Route inspection confirms exact retry returns the existing request (HTTP 200), changed payload reuse conflicts, and the database enforces unique citizen/key. No relief request was created and concurrent insert handling was not tested against the permanent DB.
- Isolated JWT check: valid synthetic token decoded, expired synthetic token rejected. No token was printed or persisted. This is decoder behavior, not a live API session expiry test.
- Live Volunteer: current account remains VERIFIED / genuine identity VERIFIED / MANUAL phone / READY / AVAILABLE; existing Shamshabad disaster declaration visible. Assignments view is clearly empty. Progress and delivery cannot be exercised without a legitimate assignment.
- Live NGO: account is UNDER_REVIEW; MANUAL representative identity is verified, representative and organization phones are unverified, and registration evidence is under review. Inventory and vehicle records are absent and their creation controls are withheld with specific blockers. Support offer form is withheld and empty-state text is clear. Assignments and affiliated-volunteer views show clear empty states. No statuses or records changed.

### Owner verification steps

Standalone backend health (run in the owner’s PowerShell only if desired):

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:18000/' -TimeoutSec 5
```

## Responsive verification — continuation 2026-12-18

Chrome DevTools emulation was used directly, at 100% browser zoom, with exact viewport values 1440×900, 768×1024, and 390×844. The public landing/portal cards and Citizen sign-in view were inspected at all three sizes. Citizen registration fields were opened and inspected at mobile width; no form was submitted. These visible views showed no evident clipping or unintended horizontal page overflow. At mobile width, the portal cards stack in one column. No source change was needed, and the existing responsive changes in `frontend/app.py` and `frontend/styles/dashboard.css` were preserved.

The authenticated dashboard matrix remains **BLOCKED pending owner sign-in**, not passed: Citizen, Volunteer, NGO and Administrator pages (including Administrator MFA-gated pages) still need inspection at all three widths. When resuming, sign in locally in the already open ResQNet tab and inspect one role at a time. Check SOS/request/chat views for Citizen; availability/assignment/chat for Volunteer; verification/inventory/offers/chat for NGO; and navigation, disasters, relief requests, approvals, Knowledge Base, AI assistant, charts/maps for Administrator. Inspect horizontal overflow, forms, data tables (intentional internal table scrolling is acceptable), cards, chatbot input/messages, and low-bandwidth controls. Do not submit operational forms during layout review. The browser’s DevTools Issues counter was nonzero and was not investigated; do not claim the page is error-free. See the latest responsive continuation section in `docs/DEVELOPMENT_CHECKPOINT.md` for the viewport matrix and evidence limits.

### Classification

| Requirement | Status |
|---|---|
| SOS/manual location behavior and SOS ownership | Isolated verified; no permanent report |
| GPS consent and validation | Isolated verified; live permission denial not tested |
| Relief idempotency | Isolated digest tests and current route/schema source verified; DB concurrency not tested |
| Volunteer availability and empty assignments | Live verified; no assignment means progress/delivery actions are untested |
| NGO review prerequisites and restricted operations | Live verified as restricted; genuine NGO operations remain externally blocked |
| Token expiration | Isolated verified; live expiry was not induced |
| 1440×900 / 768×1024 / 390×844 responsive views | Untested in current session; owner DevTools action required |
| Current standalone FastAPI health | Owner live verified | PASS on 2026-12-18; do not repeat the probe |

No code change was needed. The active runtime loaded live Volunteer and NGO data; M7C's cross-account authorization and session revocation evidence is reused. The archive inspected for this pass did not contain a runnable test suite; historical results are retained in the checkpoint and were not represented as newly run. `resqnet_db` and `resqnet_qa_db` remain untouched. M8A is **PARTIAL**. Batch 12 production preparation may be planned as a separately authorized phase with blockers documented; public deployment is not ready. Do not start Batch 12, deploy or push without the owner’s next instruction.

## Batch 12 — runtime and deployment readiness update — 2026-12-18

The owner verified `GET http://127.0.0.1:18000/` in Cursor PowerShell. It returned `Welcome to ResQNet API` and `Running`; standalone FastAPI liveness is **PASS**. This does not verify PostgreSQL readiness. No repeat probe or backend restart is needed.

For a current, read-only permanent database snapshot, connect DBeaver to `resqnet_db` and run:

```sql
SELECT current_database(), current_user, inet_server_addr(), inet_server_port();
SELECT version_num FROM public.alembic_version;
SELECT count(*) AS public_tables FROM information_schema.tables
 WHERE table_schema='public' AND table_type='BASE TABLE';
SELECT role, count(*) FROM public.users GROUP BY role ORDER BY role;
SELECT count(*) AS setup_rows, bool_and(consumed_at IS NOT NULL) AS all_consumed
 FROM public.admin_initialization;
SELECT (SELECT count(*) FROM public.documents) AS documents,
       (SELECT count(*) FROM public.document_versions) AS versions,
       (SELECT count(*) FROM public.document_chunks) AS chunks,
       (SELECT count(*) FROM public.document_chunks WHERE embedding IS NOT NULL) AS embeddings;
SELECT vector_dims(embedding), count(*) FROM public.document_chunks
 WHERE embedding IS NOT NULL GROUP BY vector_dims(embedding);
SELECT status, count(*) FROM public.disaster_events GROUP BY status ORDER BY status;
SELECT public_reference_id, status, assistance_type, resource_requirements
 FROM public.relief_requests ORDER BY id;
SELECT count(*) FROM public.approval_requests WHERE status IN ('PENDING','AWAITING_APPROVAL');
SELECT count(*) AS allocations FROM public.allocations;
SELECT count(*) AS reservations FROM public.resource_reservations;
SELECT count(*) AS assignments FROM public.assignments;
SELECT table_name FROM information_schema.tables WHERE table_schema='public'
 AND table_name IN ('checkpoints','checkpoint_blobs','checkpoint_writes','checkpoint_migrations')
 ORDER BY table_name;
SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema='public'
 AND left(sequence_name,4)='rsq_' ORDER BY sequence_name;
SELECT indexname, indexdef FROM pg_indexes WHERE schemaname='public' AND tablename='users'
 AND indexdef ILIKE '%unique%' AND indexdef ILIKE '%admin%';
```

Batch 12 corrected notification dispatch so CAPTURE is stored as `CAPTURED`, not `SENT`. Isolated fake-DB/mocked-sender checks passed for CAPTURED, SMTP accepted, and FAILED. SMTP acceptance is not inbox-delivery evidence. Keep CAPTURE enabled until an owner-approved controlled delivery test.

Before Docker/cloud use: avoid public backend host-port ingress and place TLS at a reviewed reverse proxy/load balancer; set a database hostname reachable from the API container and keep PostgreSQL private; use an EC2 instance role for S3; require HTTPS; replace MOCK identity/OTP and CAPTURE email with approved providers; complete an actual container build and health check. Compose configuration parsed successfully, but no image/container was created in Batch 12.

## Batch 12A — verified permanent database and cleanup approval gate — 2026-12-18

The owner supplied DBeaver results for `resqnet_db`; accept them without repeating SQL/network checks: revision `d71a6c4f208e`; 57 public tables (4 LangGraph checkpoints); 8 reference sequences; users ADMIN 1 / CITIZEN 2 / ORGANIZATION 1 / VOLUNTEER 1; setup consumed; one confirmed Admin MFA record; 10 v2 recovery digests and zero legacy; 6 documents / 6 versions (3 active, 3 inactive) / 4 ingestion jobs / 11 embedded chunks at 2048 dimensions; pgvector 0.8.6; one active disaster; one MANUAL_REVIEW / RED request; zero approvals, allocations, reservations and assignments; 665 constraints, zero unvalidated constraints, zero invalid indexes, and zero in all five reported integrity counters. `resqnet_qa_db` remains untouched.

No cleanup has been executed. The cleanup inventory and exact candidates are recorded in `docs/DEVELOPMENT_CHECKPOINT.md` under Batch 12A. In summary, generated caches and an empty `.cursor` directory are the only generated-artifact candidates; duplicate PDF/sample files and two currently unreferenced legacy document-processing modules require explicit owner approval before archive/removal. Preserve all databases, backups, uploaded documents, project sources and current migrations. Resolve the four pre-existing legacy-migration deletions before any cleanup commit.

The current secret-pattern review found no high-confidence credential matches in tracked/non-ignored publication candidates or reachable Git history. The root `.env` remains ignored and secret values were not printed. Security/configuration issues and production blockers are in the checkpoint. The AWS guide duplicate and user-specific local archive path in `docs/policy_sources/SOURCE_MANIFEST.md` need approval/cleanup handling; the manifest’s “knowledge base empty” statement is stale. Three internal role policies remain INTERNAL and Common Draft stays inactive pending content approval.

Do not perform Docker build/runtime, delete files, change dependencies, rotate credentials, alter either database, or deploy until the cleanup inventory has owner approval. After cleanup approval, rerun the documented non-destructive regression checks; Docker validation remains a later separately authorized step.

## Final cleanup note — 2026-12-18

Approved cleanup is complete. Bootstrap CLI output is path-free; the root AWS guide is excluded from Docker context and its duplicate was removed after byte-identity verification with the retained docs copy. Dedicated security-key entries in .env.example use non-secret generate-locally placeholders; the real root .env was not edited.

Only the approved 18 generated __pycache__ directories, root .pytest_cache, and root duplicate AWS guide were removed. All targets were inside the workspace and were not reparse points. Retained .cursor, .git, .venv, sample fixtures, document-processing modules, migrations, uploads, backups, and the docs guide. Databases and services were untouched.

Focused checks passed: 144 Python files parsed, FastAPI import with 28 routes, SQLAlchemy mapper configuration, one Alembic head (d71a6c4f208e) with no missing revision parents across 12 source revisions, .env.example placeholder consistency, and git diff --check. No Docker build, database access, or service restart was performed. Four historical migration deletions predate this cleanup and remain a compatibility risk for databases stamped at those legacy revisions; see the Development Checkpoint. Responsive desktop/tablet/mobile layout verification remains outstanding.

## Responsive UI verification continuation — 2026-12-18

Use Chrome DevTools Device Toolbar, not browser page zoom. This continuation verified authenticated Citizen, Volunteer, NGO, and Administrator views primarily at 390×844; selected Citizen/Admin assistant views at 768×1024; and one Administrator Copilot sample at 1360×900 because the current Chrome/DevTools window capped the available desktop preview below 1440 px. Public landing was inspected at 390×844 and 768×1024. The exact viewport and page coverage matrix is in `docs/DEVELOPMENT_CHECKPOINT.md` under “Responsive UI verification continuation.”

At mobile width, role dashboards, forms, status messages, empty states, SOS controls, and chatbot inputs inspected in this pass stacked without observed page-level horizontal scrolling. Wide tables intentionally retain their own horizontal scrolling. The public landing at 768 px has a confirmed layout defect: role cards are excessively narrow, causing their descriptions to wrap almost one character per line. A CSS sizing attempt did not fix the parent-width issue and was reverted. Do not mark tablet role cards as passed; fix and recheck before considering responsive acceptance complete.

Coverage remains partial: NGO and Volunteer pages were not inspected at tablet/desktop in this continuation; Administrator map and some operational pages were not inspected; not all sign-in/registration forms were revisited; and 1440×900 was not available for a complete pass. Earlier exact-size Citizen/public evidence remains noted in the checkpoint but is not extended to uninspected pages. No database, credentials, services, dependencies, or operational records were changed. Screenshots were viewed live and not exported.

## Final responsive correction — 2026-12-18

The public role cards now form four columns at desktop widths, two at tablet widths, and one on mobile. Live checks passed at 390×844, 768×1024, and 1360×900, the largest available desktop viewport. Role-card descriptions and navigation buttons remained readable and each role selection opened the matching sign-in page.

Sign-in and registration layouts were inspected for Citizen at tablet, Volunteer and NGO at tablet/desktop, and Administrator sign-in at tablet. Several Administrator operational screens and the map were inspected at tablet width. A separate two-column tablet layout for metric rows was added after finding clipped labels on approvals/allocation pages, but the authenticated session expired before its live result could be verified. The Administrator relief entry still routed to the general Relief Request Center, not a distinct triage queue. Volunteer and NGO authenticated tablet/desktop views remain unverified; earlier accepted mobile evidence remains valid. See the checkpoint matrix for exact coverage.

Focused frontend syntax, responsive source assertions and `git diff --check` passed. No database, backend, service, credentials or records changed. Overall responsive acceptance remains **PARTIAL**. Exact 1440×900 was unavailable; 1360×900 was used and reported as such. Browser control was stopped by the physical Escape key, so no further live verification was performed.

## Final responsive and Administrator triage continuation — 2026-12-18

Administrator request triage now opens on its own first tab rather than the Citizen-only submission tab. It uses the existing Administrator list API and adds filters for disaster, priority and status. Request review includes description, people count, location/uncertainty and status history; links lead to the existing Supervisor, Human Approvals and Allocation Tracking stages. Do not approve, reject, analyze, allocate or dispatch a request without the authorized workflow and owner approval where required.

Live Administrator verification showed the current request and status history, confirmed the `MANUAL_REVIEW` filter, and confirmed full metric labels with no page-level horizontal overflow at the available 546×721 browser pane. This is not an exact 390×844, 768×1024, 1360×900 or 1440×900 measurement. The browser pane exposed no device viewport control in this session. The four requested viewport sizes remain outstanding pending Chrome DevTools device emulation or an existing automation viewport feature. Authenticated Volunteer, NGO and Citizen responsive views were not revisited; use prior accepted evidence as recorded, not as proof of the outstanding viewport matrix.

Focused checks passed: frontend Python syntax, read-only assertions over the queue filters/navigation and existing backend role dependencies, and `git diff --check`. The active `tests/` folder was previously removed, so no repository test suite was available. No records, services, credentials, databases or dependencies changed. Isolated full lifecycle testing remains outstanding; no production workflow action was taken.

## Responsive verification continuation — 2026-12-18 (viewport mismatch)

The native Chrome DevTools Device Toolbar was set to 390×844, but the target page's inspected `window.innerWidth` returned 125. The preview therefore did not provide trustworthy evidence for a 390 CSS-pixel viewport. Do not mark the public page or any authenticated page as passing at the exact requested viewport based on this run. The current Chrome tab was on the public landing page; no fresh role login was performed in this continuation.

Source review found that the public hero kept its two-column Streamlit layout below the mobile breakpoint. Added a keyed hero container and a scoped single-column rule at widths ≤600px so the text and artwork can stack. This is a source correction only; the mismatched emulation prevented reliable live verification. The previously completed Administrator triage verification remains as recorded above (546×721 only), not as an exact responsive viewport result.

Focused checks passed: `py_compile` for `frontend/app.py` and `frontend/pages/01_Relief_Requests.py`, plus `git diff --check` for the changed frontend and acceptance documents. No relevant active test suite is present. The four-role responsive sweep, authenticated tablet/desktop checks, and isolated end-to-end workflow remain incomplete; no operational action, database change, service restart, credential change, or dependency change occurred. Responsive and MVP acceptance remain **PARTIAL**.

## Final responsive and triage verification — 2026-12-18

The Administrator Relief Requests route is available at `pages/01_Relief_Requests.py`; the Administrator first sees the triage queue, not Citizen submission. The page heading and summary are role-specific, so Admins see “Administrator Relief Request Triage” and Citizens see “Relief Request Center.” Current status, request quantities, location confidence/uncertainty, next action, status history, and reason-required rejection UI were visible on the existing `RSQ-REQ-000001` review. At mobile 390×844 and tablet 768×1024 the reviewed controls stayed within the page width. Exact 1360×900 and 1440×900 browser measurements from the prior DevTools pass are retained in the checkpoint; a resumed emulator session was capped at 1307 CSS px when attempting to recreate desktop width.

For `MANUAL_REVIEW`, the next-action message now says that the request is already in manual review and offers AI analysis or rejection with a reason. This was verified live after changing the status filter, which reran the page without changing records.

Do not treat triage as approval or dispatch. The route’s approval path remains the existing persistent AI/Supervisor → Human Approvals workflow; dispatch is a distinct Administrator action after an authorized allocation. No action was submitted during this responsive pass.

Focused frontend compilation, source assertions for role heading/triage access and backend guards, and `git diff --check` passed. The active tests directory is absent; no automated UI suite was run. Full responsive acceptance remains **PARTIAL** because Citizen, Volunteer, NGO, and all Administrator operational pages were not each rechecked at every viewport. The full isolated lifecycle was not run; `resqnet_qa_db` remained untouched and permanent records were not changed. Do not declare MVP completion or public deployment readiness from this evidence alone.

## Final responsive acceptance closure — 2026-12-18

Public landing role cards at 768×1024 are **PASS** based on the previously live DevTools result accepted for this closure. The defect is already corrected: the parent card container stretches to full width; its columns use a two-column grid from 600px through 1023px, a single column below 600px, and four columns above that range. Existing live mobile and desktop checks passed; source selectors/breakpoints were reviewed again. No source correction or dependency change was needed.

Administrator triage results and previous role-specific responsive results remain recorded in `docs/DEVELOPMENT_CHECKPOINT.md`. This closure did not repeat the multi-role page sweep. Remaining unvisited role/page/viewport combinations remain untested and the overall responsive acceptance remains **PARTIAL**. The current browser session was Administrator; the available device emulator capped a new desktop width attempt at 1307px, so exact desktop dimensions were not remeasured in this closure. No service restart, new authentication, database operation, or record change occurred.

## Agentic AI/HITL acceptance preflight — 2026-12-18

Before running stateful agent/HITL acceptance, confirm `resqnet_qa_db` in DBeaver with read-only queries. The local bounded preflight attempt raised a sanitized `OperationalError` before database identity was returned. No test was run and no DB mutation or external-provider call occurred. Isolation is not yet guaranteed, so do not run integration scripts or start the workflow.

Proposed safe execution: a separate process-local `DATABASE_URL` override targeting only `resqnet_qa_db`, identity assertion before application import/use and before every commit, no automatic migrations, and stop unless the QA revision matches source head `d71a6c4f208e`. Keep captured notifications; use synthetic-only data. Candidate fixtures are one clearly marked synthetic disaster, one five-packet successful-path Citizen request, one zero-stock shortage request, and only the test actors, eligibility provenance, volunteer availability, NGO inventory, QA-only policies, and vectors needed after inspecting existing QA records. Reuse existing labeled QA fixtures where possible. Never copy production accounts/policies or claim a mock/synthetic verification is real. Do not reset or drop QA or permanent DBs; leave created QA records for review.

Wait for the owner’s read-only identity/revision/schema results and explicit approval of the exact fixture list before any insertion. The agent/HITL integration verification is currently **BLOCKED**.

The owner has since verified the QA database in DBeaver: `resqnet_qa_db`, revision `d71a6c4f208e`, 57 matching base tables, pgvector 0.8.6, and all four LangGraph checkpoint tables. A second local read-only preflight still failed before database identity could be read. Do not repeat the DBeaver queries. Use the prepared root-level `.resqnet_qa_preflight_readonly.py` from Cursor to inspect live identity and sanitized aggregate QA counts; command:

```powershell
& ".\.venv\Scripts\python.exe" .\.resqnet_qa_preflight_readonly.py
```

This runner only queries and sets its database transaction read-only; it contains no mutation, reset, migration, or deletion path. Confirm its `LIVE_DATABASE` and revision output before proposing any insertion. After reviewing counts/labels, present the exact fixture set and wait for explicit owner approval. Until then the M5/HITL stateful acceptance remains **BLOCKED**.

### Guarded local nine-agent/HITL runner — 2026-12-18

The owner approved a bounded synthetic acceptance run in `resqnet_qa_db`. Do not use production accounts or the root `.env` database target for writes. The guarded runner `.resqnet_qa_agentic_acceptance.py` derives a process-only URL for the QA database, checks actual `current_database()`, Alembic revision, 57-table schema and all four checkpoint tables before app imports or writes, and requires hidden authentication for the existing QA Administrator (MFA), Citizen, Volunteer and eligible NGO. It uses local-only document storage, CAPTURE notifications and disabled tracing. The approved scenarios include two QA-only policy fixtures, a 45-packet read-only shortage analysis using existing offer limits, the five-packet positive workflow, and a conditional shelter workflow. It neither alters identity/phone/organization verification nor uses S3, real email/SMS, migrations, Docker or AWS.

To run from a Cursor PowerShell terminal at `<project-root>`:

```powershell
& ".\.venv\Scripts\python.exe" .\.resqnet_qa_agentic_acceptance.py
```

The runner then prompts for a final local run phrase before approved mutations. Enter account values only into hidden prompts. Return only sanitized role/status, agent, checkpoint, retrieval, allocation, delivery and aggregate-count output. Do not paste credentials, tokens, personal data, document excerpts or private coordinates. Any already committed QA records are retained for review if a later stage stops. The runner has passed syntax and whitespace checks but has not yet been executed; no QA writes or live AI requests have been made by Codex. Actual nine-agent/HITL acceptance remains pending the owner-run command and results.

### QA Administrator login 401: read-only diagnosis

The HTTP 401 can mean unknown/inactive account, password mismatch, wrong TOTP, or a TOTP step already consumed. Missing/unconfirmed MFA enrollment returns 403; MFA decryption/key incompatibility is a different failure before code comparison. The runner’s login request uses the existing API’s email/password/`mfa_code` fields and does not bypass MFA. A prior checkpoint records that the QA Administrator password generated during an earlier test was not retained, so a password mismatch is likely but must be confirmed without guessing.

Run a no-login, read-only check from `<project-root>`:

```powershell
& ".\.venv\Scripts\python.exe" .\.resqnet_qa_agentic_acceptance.py --admin-auth-check
```

Enter the existing QA Administrator email/password and fresh authenticator code only into the hidden local prompts. The check first confirms only `current_database() = resqnet_qa_db`, then confirms reserved QA email domain, account state, password match, MFA enrollment, ciphertext decryption, TOTP match and replay status. It skips the completed schema/table preflight; it does not call login, consume the TOTP step, create a session, or write any database record. Share only the `ADMIN_DIAG=...` lines. Do not reset the synthetic Administrator unless a separate, explicit approval is provided.

The runner’s earlier mock-organization aggregate was also corrected: eligibility blocker strings intentionally do not reveal `MOCK`; the count now uses existing phone-proof provenance and latest identity `is_mock` state. Security eligibility rules are unchanged.

### Continue QA acceptance without QA credential recovery

The owner accepted permanent login/MFA/RBAC verification and asked to avoid further QA password recovery. The owner-approved synthetic QA mutation scope remains in effect. Use the runner's controlled in-process role context for service and route integration; this does **not** count as password/JWT/session/MFA authenticated HTTP end-to-end testing.

From Cursor PowerShell at `<project-root>`, run:

```powershell
& ".\.venv\Scripts\python.exe" .\.resqnet_qa_agentic_acceptance.py --synthetic-context
```

The mode selects only existing active users from reserved test email domains in `resqnet_qa_db`, requires the existing Administrator MFA enrollment to be confirmed, and selects a Volunteer and NGO only when the real eligibility services report them eligible. It installs a process-local FastAPI `get_current_user` dependency override in the runner's in-process `TestClient`, returning the actual QA database user for the explicit role selector. No credentials or tokens are created; production authentication code and the running application are unchanged. Normal route `require_roles` checks, operational eligibility, API handlers, transactions, agent services and LangGraph checkpoint services remain active. The approval service still checks the existing confirmed Administrator MFA record.

Before any writes, the runner checks configured and live database identity are `resqnet_qa_db`, confirms current Alembic revision matches the source head, verifies the application engine's actual database, and relies on the existing workflow implementation's shared request SQLAlchemy connection for PostgresSaver. The owner's accepted 57-table and checkpoint-table preflight is reused rather than recounted. It sets notification delivery to CAPTURE, local document storage, and tracing off; no production S3, real email/SMS, permanent database, root `.env`, migrations, or identity changes are used. It tests Citizen/Volunteer/NGO denial on an Administrator-only route, Administrator access, and denial of approval/dispatch to non-admin actors.

The runner still pauses for the exact local phrase `RUN RESQNET QA ACCEPTANCE` before writing approved, clearly labeled QA fixtures. If any isolation, actor eligibility, revision, API, provider, or workflow gate fails, it stops and reports a sanitized category; already committed QA records are retained for owner review. Return only sanitized result lines. Clearly distinguish service/in-process execution and role-guard results from authenticated HTTP login/MFA results, which remain untested by this mode. No results are claimed until the owner runs the command and returns its output.

### Resume after the synthetic FOOD request conflict

The previous runner output did not preserve the HTTP 409 response detail, so its precise cause is unknown. The relief-request API can return 409 for an inactive/closed disaster, unsupported requested category, idempotency conflict, or database integrity conflict. Location/area eligibility failures are normally 422. The runner now reports the application's safe eligibility code before request insertion and classifies a subsequent HTTP error using an allowlist; it never prints raw request/response bodies or coordinates.

Resume the same approved run with:

```powershell
& ".\.venv\Scripts\python.exe" .\.resqnet_qa_agentic_acceptance.py --synthetic-context
```

The runner reuses the existing affected area, zone snapshot, category and Volunteer availability. It validates and reuses the existing two active policy versions and their six 2048-dimensional embeddings; it skips re-upload, re-ingestion, re-embedding and the already passed four-role RAG checks. It reuses exact synthetic requests and existing pending/approved proposal state, and stops if non-QA requests or unexpected/partial policy fixtures are found. Synthetic incident coordinates are labeled `MANUAL_COORDINATES`, not browser GPS. The run phrase remains required before approved mutations.

If it reports `FOOD_REQUEST_ROOT_CAUSE=APPLICATION_ELIGIBILITY`, return that line and the `FOOD_REQUEST_PRECHECK` line only; no request was written. If the API returns a 409, return only the `SYNTHETIC_REQUEST=FAILED` line with its safe code/category. Do not paste request bodies, response bodies, credentials, or private data. Do not repeat successful RAG checks or reset the QA database.

#### CMD resume after fixture-gate correction

The generic fixture inspection stop was traced to a `KeyError` in the runner: its Citizen-profile check referenced `user_ids["CITIZEN"]` before synthetic actor IDs were populated. The check now uses a read-only count of active Citizen profiles joined to active Citizen users. Read-only inspection failures now include only the phase name, exception class, safe category, and `writes_attempted=False`; exception text and database details remain suppressed.

From CMD with the current directory set to `<project-root>`, run:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context
```

This keeps the accepted local database guard and will reuse the area, zone snapshot, Volunteer availability, policy versions and embeddings. The runner will emit the FOOD eligibility code before any new request write, then continue the approved workflow if the request is eligible. At the confirmation prompt, enter `RUN RESQNET QA ACCEPTANCE`. Return only the fixture-gate and FOOD precheck/root-cause lines or the safe HTTP error line.

### Inspect committed QA workflow state without rerunning acceptance

The earlier `RUNNER=STOPPED` output did not record its execution stage or exception, so the exact historical exception and traceback cannot be reconstructed from that output. The updated runner logs safe stage, exception class/category/message, and bounded file/line/function frames for future stops. It never prints raw exception text or SQL parameters.

To inspect records committed by the prior run, run this **read-only** diagnostic first from CMD in `<project-root>`:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --inspect-qa-state
```

It checks the QA target and current revision, marks its transaction read-only, and reports aggregate synthetic request, agent run/execution, approval, allocation, reservation, assignment, delivery, inventory movement, notification, and checkpoint counts, plus existing area and policy/chunk counts. It does not prompt for mutation confirmation or run agents. No record IDs, emails, coordinates, or personal values are emitted.

The owner reported that the prior CMD run passed QA identity/revision, synthetic actor/RBAC, and fixture checks before stopping after confirmation. Its later failure stage and committed QA records remain unknown until this diagnostic is run locally. Codex's separate execution stopped before reading live database identity; because the owner CMD connected successfully, this indicates a Codex-process connectivity restriction rather than proof of a PostgreSQL outage. Review the read-only aggregate output before another full run. Use the stage-aware synthetic-context runner only after the existing state is understood; it is designed to reuse committed fixtures and fail closed on unexpected state.

### Geospatial FOOD precheck correction — 2026-12-18

The QA FOOD request precheck passed an ISO timestamp string directly to `disaster_eligibility()`, whose classifier requires a Python `datetime`. The public relief API receives the same timestamp as JSON and Pydantic parses it, so this was a QA runner-only type mismatch. The runner now parses the timestamp for its direct service call and retains the ISO string in the HTTP JSON payload. Application eligibility, location freshness, accuracy, boundary, affected-area, and zone rules are unchanged.

Focused regression suite: `tests/test_geospatial_acceptance.py` — **10 passed**. Coverage includes zone classes and boundaries, invalid/missing coordinates, unavailable zone configuration, stale/inaccurate readings, request-schema timestamp parsing, and disaster eligibility before request submission.

The requested `--inspect-qa-state` attempt in the Codex process failed at the bounded QA connection/identity stage with SQLAlchemy `OperationalError` before `current_database()` returned. No QA data was read or modified by this attempt. The exception category is known but its underlying network cause is not. Inspect committed state locally before resuming; from CMD at `<project-root>` run:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --inspect-qa-state
```

This mode is read-only and must confirm `resqnet_qa_db` before reporting aggregates. Do not start the mutating acceptance run until those counts have been reviewed. The nine-agent/HITL lifecycle remains unverified and is not marked passed.

### QA disaster request-window blocker — 2026-12-18

The latest owner execution passed the timestamp-type precheck and stopped with `DISASTER_INACTIVE`. The runner reports lifecycle status (`ACTIVE`/`RESPONSE`) separately from the time-window rule. For an active lifecycle status, the application returns this code when `started_at` is in the future or `expected_end_at` is in the past. The location classifier returned RED; its `uncertainty=True` is not the source of this code. Uncertainty is handled after the disaster time-window gate and can route a boundary/UNKNOWN point to manual review.

The prior aggregate inspection confirms one active area and one zone snapshot by count, but not the start/end window or exact snapshot version. No fixture dates can be declared verified. Run the read-only diagnostic from CMD at `<project-root>`:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --inspect-qa-state
```

Review the `DISASTER_WINDOW` line. It reports only status and booleans (`status_allows`, `start_allows`, `end_allows`, `window_allows`, `activated_at_present`, `current_zone_snapshot`, `active_areas`) and no timestamps, coordinates, or personal fields. Do not rerun the mutating acceptance command until this read-only check confirms the fixture is temporally eligible and its current zone snapshot exists.

If `end_allows=False`, use the existing Administrator disaster-edit workflow/API on this synthetic QA disaster to set a bounded future end time and preserve its audit event. Do not edit SQL directly, change lifecycle state outside the transition service, or touch `resqnet_db`. If `start_allows=False`, have the owner review the synthetic start time through the same authorized edit path. After a confirmed correction, resume with:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context
```

The runner still enforces database isolation and the exact confirmation gate. Regression result: `tests/test_geospatial_acceptance.py` — **20 passed**; compile and diff checks passed. Persistent HITL and downstream allocation/dispatch/delivery acceptance remain unverified.

### Owner-approved QA disaster end-time extension — 2026-12-18

The owner confirmed the existing synthetic QA disaster has an expired end time and approved extending only that field to 48 hours after current UTC time. The guarded runner performs the correction only after the existing exact confirmation phrase. It uses the existing Administrator-authenticated `PUT /disasters/{id}` API; it does not edit SQL or alter lifecycle status. Before the request it requires the event's `SYNTHETIC_QA_ONLY` label, allowed lifecycle status/start time, matching current zone snapshot, and at least one active affected area. Afterward it verifies the audit count increased by one and that status, start, activation timestamp, coordinates, radii, zone version, categories, area count, and snapshot count are unchanged. The persisted end time must match the requested UTC time (within one second), and the time window is immediately revalidated. The existing full `disaster_eligibility()` check still gates FOOD request submission.

`activated_at` is absent in the supplied inspection. The activation service normally sets it, but eligibility does not use it. The runner reports activation-event presence and preserves this field; it does not fabricate/backfill activation history. Thus activation-history acceptance remains limited even if the request workflow proceeds.

From CMD in `<project-root>`, run the read-only inspection first:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --inspect-qa-state
```

Review `DISASTER_WINDOW` and activation-history flags. Then run the guarded acceptance command:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context
```

At the existing prompt, enter exactly `RUN RESQNET QA ACCEPTANCE`. The conditional update and all remaining workflow mutations stay inside `resqnet_qa_db`. Stop and return sanitized output if the runner reports a preservation, audit, snapshot, or time-window revalidation failure. No HITL, allocation, dispatch, or delivery result is claimed before owner execution.

### Resume QA from Supervisor proposal stage after HTTP 422 — 2026-12-18

The owner-reported HTTP 422 was caused by the QA runner's proposal body: `policy_question` was present while `policy_document_id` was omitted. `SupervisorProposalInput.validate_inputs` requires the pair and raises a Pydantic `value_error`, so FastAPI rejects the request before the route, request-status checks, location handling, NVIDIA call, LangGraph checkpoint, or HITL workflow. The route permits the existing `SUBMITTED` request state. The runner now reuses the active `SYNTHETIC_QA_ONLY Shared Policy Fixture`, verifies that ADMIN is among its authorized roles, and sends its existing document ID with the synthetic question. Existing embeddings are untouched. The existing synthetic Admin reviewer remains required.

The runner now reports schema failures as an allowlisted code plus safe schema field names and error types; it never emits raw validation messages or input values. Known business failures are separately mapped to fixed codes. Location uncertainty is not the cause of this schema error; its existing manual-review and boundary rules remain unchanged.

To resume at proposal testing without duplicating the already-created FOOD and shortage requests or rerunning the owner-verified read-only shortage analysis, use CMD from `<project-root>`:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --resume-supervisor
```

The runner confirms QA database identity/revision, verifies exactly one of each existing request, the active area/current snapshot and reusable policy fixtures, and keeps the existing confirmation prompt. It will reuse any existing proposal/checkpoint state and stop if the current request is no longer proposal-eligible. At the prompt, enter exactly `RUN RESQNET QA ACCEPTANCE`. Do not report agent execution, HITL, allocation, dispatch or delivery as passed until the owner returns actual result lines.

Focused regression run: `tests/test_supervisor_proposal_contract.py` plus `tests/test_geospatial_acceptance.py` — **24 passed**. Compilation and diff checks passed. Codex did not connect to or mutate either database during this correction.

### QA Supervisor HTTP 403 at specialist stage — inspect, then resume

The prior 403 came from explicitly selecting the role-authorized `SYNTHETIC_QA_ONLY` shared policy for a FOOD request. Request-scoped applicability correctly excluded that category and returned an access denial. The QA runner now uses normal FOOD-scoped retrieval instead. No non-applicable synthetic fixture is cited as FOOD policy; missing evidence remains a human-review condition. Existing QA documents and embeddings are reused unchanged.

First review current QA workflow aggregates with the bounded read-only inspector from CMD at `<project-root>`:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --inspect-qa-state
```

If there is no pending/approved proposal or other inconsistent workflow state, resume at Supervisor proposal:

```cmd
echo RUN RESQNET QA ACCEPTANCE| .venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --resume-supervisor
```

The existing exact confirmation gate remains. The failed AgentRun is retained; it is not deleted or overwritten. The older persisted failure may show agent/class as `NOT_RECORDED`, because those safe diagnostic fields were added in this correction. Stop if inspection shows an unexpected approval/allocation or the resumed workflow fails. Return only sanitized runner output before further changes. Do not claim HITL, allocation, dispatch, delivery, or nine-agent acceptance until actual run output verifies those stages.

### Read-only QA inspector AttributeError

The inspector queried `Notification.status`, but the model column is `Notification.email_status`. The query is corrected; no database write is involved. Rerun the bounded inspection to collect actual aggregate counts before resuming:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --inspect-qa-state
```

Return the aggregate output. Do not rerun Supervisor acceptance until the existing run/approval/allocation/checkpoint state is reviewed.

### Supervisor approval checkpoint HTTP 503

The guarded runner uses in-process `TestClient`, sets its SQLAlchemy engine to the isolated QA URL before importing the app, and verifies `current_database()`. The approval checkpointer uses the same psycopg driver connection as the SQLAlchemy request session to preserve transaction boundaries. The app defines no lifespan/startup handlers; separately running FastAPI or Streamlit servers is not required for this runner.

The earlier failed run stored only `OtherError`, so its underlying class and source frame cannot be reconstructed. The diagnostic patch records bounded class/category/location for future failures without printing exception text or connection details. First run the read-only `--inspect-qa-state` command above and review approval, run, and checkpoint counts. If no conflicting or pending workflow exists, use the documented `--resume-supervisor` CMD invocation to capture the improved diagnostic or verify the pause. Do not change checkpointer configuration or claim HITL acceptance until the runner verifies persisted checkpoint state.

### Supervisor-to-approval HTTP 503 root cause and isolated probe

The owner’s trace at `approvals.py:135` identified an application HTTP 409, not a checkpoint failure. `SessionLocal(autoflush=False)` meant the completed Supervisor `AgentRun` was not visible to the approval service's query. The Supervisor route now explicitly flushes that completion before creating the approval; expected application HTTP errors are no longer converted into generic checkpoint 503s.

First use `--inspect-qa-state` and confirm there is no RUNNING Supervisor run or active/approved allocation proposal for the FOOD request. Then isolate the real PostgreSQL checkpoint/interrupt operation without agents, model calls, or committed records:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --diagnose-approval-checkpoint
```

This guarded probe uses existing synthetic QA actor/request rows, inserts only uniquely labeled probe rows in one transaction, invokes the existing PostgreSQL checkpoint service through the caller’s SQLAlchemy connection, verifies `AWAITING_APPROVAL`, and rolls back. It refuses to proceed when a conflicting active workflow exists and checks for zero residual probe rows after rollback. It does not make an approval decision or create allocations. If it passes, return its output; then resume the approved acceptance at the Supervisor stage. If it fails, share only the sanitized `CHECKPOINT_PROBE` diagnostic. Do not run the full Supervisor acceptance to diagnose the previous application 409.

The probe selector now uses the full reserved QA email-domain allowlist, not only `@example.com`. Historical FAILED Supervisor runs are allowed; only a currently RUNNING run or a pending/approved proposal blocks the probe. Rerun the state inspector, then the rollback-only diagnostic command above. Do not rerun full acceptance for this selector correction.

### Resume the existing pending QA HITL decision only

The previous HTTP 422 was the existing approval endpoint's required explicit acknowledgment for an uncertain incident location. The QA payload omitted `location_uncertainty_acknowledged`; the pending proposal and checkpoint remained unchanged. The runner now has an approval-only mode. First inspect state read-only:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --inspect-pending-hitl
```

If it reports exactly one pending proposal, a completed run, `AWAITING_APPROVAL`, no allocation/reservation, and the expected synthetic FOOD request, submit only the existing Administrator decision and resume:

```cmd
echo RESUME QA HITL APPROVAL| .venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --resume-pending-hitl
```

At the prompt, enter exactly `RESUME QA HITL APPROVAL`. The script does not rerun agents, NVIDIA, RAG, proposal creation, or checkpoint initialization. The decision payload records the uncertainty acknowledgment and explicitly notes that no applicable policy citations were available. It preserves the no-evidence limitation and creates no citations. Approval will execute the existing approved QA allocation workflow according to the normal transactional service; dispatch and delivery are not performed by this approval-only command. Stop if any precondition differs or the API returns a non-200 response.

The owner subsequently confirmed the existing HITL approval resumed successfully and produced one allocation and one reservation; the checkpoint is `APPROVED`, uncertainty was acknowledged, and policy citations remain zero. This is a positive QA HITL result only. The owner output had zero assignments, so do not mark dispatch/delivery complete yet.

### Resume only the already-approved QA allocation operations

First run the bounded read-only check. It must show the existing synthetic FOOD request, one approved proposal, checkpoint `APPROVED`, one allocation, existing reservation(s), and no duplicate allocation. It also reports existing assignment and delivery counts without IDs or personal data:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --inspect-approved-qa-operations
```

If the state is consistent, resume only dispatch and fulfillment using the existing proposal/allocation. The runner requires the exact confirmation `RUN QA OPERATIONAL CONTINUATION`:

```cmd
echo RUN QA OPERATIONAL CONTINUATION| .venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --resume-approved-qa-operations
```

This mode does not execute the Supervisor, agents, NVIDIA, RAG, or checkpoint initialization and does not create another request, proposal, allocation, or reservation. It uses existing dispatch, responder acceptance/start/progress, and Administrator-manual synthetic delivery APIs; checks ownership and current operational eligibility; checks dispatch idempotency and duplicate progress/delivery protection; verifies inventory/reservation reconciliation and Citizen tracking; and submits assignment email only through the process-local CAPTURE transport. Administrator-manual QA delivery evidence is synthetic and is not a genuine recipient confirmation. Stop on any prerequisite mismatch or non-success response; preserve committed QA state and inspect again before resuming.

Focused source/guard tests for this continuation passed (3 tests; 5 including the HITL resume tests). Live dispatch, responder operation, delivery, ledger reconciliation, request closure, and notification capture remain unverified until the owner runs the guarded command and supplies its sanitized output.

#### Dispatch succeeded but assignment count is zero

The owner later reported `DISPATCH=PASS`, an idempotent repeat, and zero assignments. This is not evidence that dispatch failed: the application creates an assignment during the approved allocation transaction only if the approved plan carries a Volunteer or organization responder reference. Dispatch does not create assignments. The runner's prior message attributed assignment creation to dispatch incorrectly. Do not repeat dispatch, reset the allocation, or fabricate an assignment.

The owner should run the read-only operation inspector again; it now reports only whether the approved plan and allocation contain Volunteer/organization references, plus aggregate assignment counts:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --inspect-approved-qa-operations
```

Only if the output confirms an existing assignment with the expected responder reference and eligibility should the owner resume the operational continuation:

```cmd
echo RUN QA OPERATIONAL CONTINUATION| .venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --resume-approved-qa-operations
```

For an allocation already `DISPATCHED`, that mode now skips the dispatch endpoint. With zero assignments, it stops without changing anything. If both responder references are absent, the approved allocation is inventory-only and the current APIs provide no separate safe assignment-creation path; responder fulfillment requires a separately reviewed proposal/allocation workflow. If a responder reference exists but its allocation-time assignment row is absent, treat it as an integrity issue and stop for review. Delivery verification, inventory reconciliation, request closure and notification capture remain unaccepted until actual owner-run evidence confirms them.

#### Latest approved QA operation is inventory-only

The owner’s read-only inspector confirms the existing proposal/allocation have no Volunteer or organization reference, one inventory reservation/allocation item, `DISPATCHED` state, and no assignment/delivery. The allocation service creates a responder assignment transactionally only when a real eligible responder reference is in the approved proposal; dispatch is a separate inventory operation and cannot add an assignment. Do not rerun dispatch or change this record.

To find the exact Volunteer matching gate, run this bounded read-only command in Cursor CMD:

```cmd
.venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --inspect-approved-qa-operations
```

Review `RESPONDER_MATCH_DIAGNOSTIC`: stored recommendation, current candidate kinds, profile eligibility, availability declaration/status/window, capacity, FOOD skill, area match and confirmed-distance availability. A profile eligibility count alone does not guarantee request-specific match eligibility. Codex cannot reach the owner’s local PostgreSQL listener, so the exact failed gate is not yet established.

The currently dispatched allocation cannot be turned into an assignment through a supported post-dispatch path. If the read-only diagnostic identifies a correctable condition in the existing synthetic Volunteer’s disaster declaration, any correction must use the supported Volunteer API and preserve genuine identity/phone eligibility and audit history. Completing a new responder-backed delivery scenario then requires owner approval for one new labeled synthetic FOOD request and its standard proposal/HITL/allocation/reservation/assignment/dispatch/progress/delivery lifecycle, after confirming remaining eligible stock. No such mutation has been made. Historical disposable Batch 9 assignment/delivery tests remain isolated evidence and do not close this current database-backed gap.

Current QA acceptance: persistent HITL, inventory allocation/reservation, and separate dispatch are owner-verified PASS. Responder assignment, progress, delivery, inventory reconciliation, request closure and delivery notification capture remain BLOCKED. Preserve the existing dispatched QA operation intact.

#### Owner-approved final responder-backed scenario

The read-only matcher diagnosis confirmed the existing synthetic Volunteer passes profile, declaration status, capacity, FOOD skill and service-area checks; the disaster-specific availability time window alone is closed. Confirmed-distance is unavailable, but area match is true, so no coordinate change is needed. The responder-specific runner corrects only that existing declaration window through its Volunteer API and records an audit event. It preserves identity/phone verification, skill, capacity, area and location fields.

Run the one guarded, resumable lifecycle command from the project-root CMD after reviewing the current QA state. It reuses the existing synthetic disaster and actors, verifies authoritative Volunteer match and at least five remaining eligible offered FOOD packets before creating one labeled FOOD request, then proceeds through the existing Supervisor, checkpoint, approval, allocation, assignment, separate dispatch, progress, partial/final synthetic delivery, ledger, notification capture and Citizen tracking services. It does not use the already-dispatched inventory-only request for assignment, alter that allocation, repeat RAG ingestion/embeddings, or perform authentication/checkpoint preflights beyond the required guarded DB identity/revision check.

```cmd
echo RUN RESQNET QA RESPONDER LIFECYCLE| .venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --responder-qa-lifecycle
```

The runner itself requests the exact phrase `RUN RESQNET QA RESPONDER LIFECYCLE`. This is the only command needed; if interrupted after a committed milestone, re-run the same command and the runner inspects request, proposal, allocation, assignment, progress, delivery and notification state before continuing. It stops rather than repeating a completed Supervisor analysis without a reusable proposal. If it stops, retain all records and share only sanitized stage/status output; do not reset or delete QA rows. Delivery confirmation is administrator-manual synthetic evidence and must not be described as a real recipient verification.

Completion remains **PENDING** until the owner provides the sanitized `FINAL_RESPONDER_QA=PASS` output. Even after that, Batch 12 may close only if critical negative requirements are supported by the existing focused regression evidence and no required acceptance scenario remains untested.

#### Responder request `MANUAL_REVIEW_REQUIRED` on first attempt

The failed new-request POST did not persist a request: the runner had just found zero existing rows for its unique label, and the application checks eligibility before adding a relief-request row. The cause was the runner copying the old request's historical timestamp into a new request. New request submissions enforce location freshness; the old synthetic manual-coordinate record was outside the 900-second threshold and correctly fell into manual review.

The runner now preserves the source as `MANUAL_COORDINATES` (it stops if the source is browser GPS), keeps the already synthetic coordinates/address/accuracy, and sets a current submission timestamp for this new synthetic manual-coordinate entry. It explicitly reports that no browser GPS is claimed and checks for a persisted row after a rejected POST. This is a fixture correction, not a relaxed eligibility rule. Run the same guarded command again; it reuses the existing availability-window update and creates the one labeled request only if the authoritative submission check passes:

```cmd
echo RUN RESQNET QA RESPONDER LIFECYCLE| .venv\Scripts\python.exe .resqnet_qa_agentic_acceptance.py --synthetic-context --responder-qa-lifecycle
```

If it stops, preserve committed state and return the sanitized stage output. Do not repeat location data in chat.

## Batch 12 final critical local acceptance — owner verified — 2026-12-19

The owner’s guarded QA runner reported `FINAL_RESPONDER_QA=PASS`: the new synthetic request, approved allocation and Volunteer assignment completed; delivery was 5/5 by synthetic Administrator-manual confirmation; inventory ledger was consistent; reservation was `DISTRIBUTED`; notification was `CAPTURED`; and Citizen tracking showed `COMPLETED`. This verifies the critical local lifecycle through the supported application services, including persistent Supervisor/HITL and separate dispatch. The synthetic manual delivery is not evidence of actual recipient delivery. The earlier inventory-only dispatched operation and historical QA records remain preserved.

**Batch 12: PASS for critical local MVP acceptance.** No database or test was rerun for this documentation update. Keep `resqnet_qa_db` until separately authorized backup and cleanup.

### Batch status summary

| Batch | Status for critical local acceptance | Carry-forward limitation |
|---|---|---|
| 1 Foundation | PASS | — |
| 2 Database/schema | PASS | — |
| 3 Authentication/RBAC | PASS | QA runner mode does not exercise HTTP login/MFA. |
| 4 Identity/onboarding | PARTIAL | Genuine NGO registration and deferred provider verification. |
| 5 Disaster/location | PASS | GPS denial/manual fallback edge cases remain. |
| 6 Relief requests | PASS | Additional SOS edge cases remain. |
| 7 Responder operations | PASS for Volunteer; PARTIAL for genuine NGO operations | NGO prerequisites remain legitimate and unresolved. |
| 8 Knowledge Base/RAG | PASS technical | Common Draft inactive; content approval remains required. |
| 9 Agentic/HITL | PASS for critical synthetic responder-backed flow | Synthetic policy citations/provider quality are not production acceptance. |
| 10 Role assistants | PASS technical | Generated-answer and multilingual quality remain limited. |
| 11 Frontend | PASS for critical local workflows | Exact responsive viewport-by-role matrix incomplete. |
| 12 Integration | PASS for critical local MVP acceptance | Docker/cloud runtime and production preparation remain. |

The acceptance is limited to the critical local MVP path; it does not claim every feature or noncritical edge case passed.

### Deferred checks and Docker preparation boundary

Deferred checks include the exact responsive viewport matrix, GPS-denial/manual fallback and further SOS cases, broad model-generated/multilingual quality, genuine NGO registration/operations, official content approval for the Common Draft, and real SMTP delivery. Production readiness still requires current provider health, independently verified network/TLS/database connectivity, production monitoring and deployment checks. The owner reports a public deployment; independent public availability could not be confirmed from this verification environment.

**Docker local smoke: PASS (owner verified).** Both containers were healthy, all 12 Alembic migrations completed against the isolated Docker smoke database, and browser access was verified. The explicit migration URL safeguard remains required. The ignored `.env.docker` file must remain private.

**AWS / public deployment: OWNER-REPORTED DEPLOYMENT; LIMITED INDEPENDENT VERIFICATION.** The owner reports `https://resqnet-india.duckdns.org` is deployed from `92fc145f324c7908924513e8c6cd8b26eab5de7f`, which GitHub confirms is current `master`. This environment could not resolve the hostname, so live availability and running revision are not independently confirmed. **Owner-reported / owner-verified cloud checks:** after deploying the Gemini REST correction, the owner ran a live EC2 Gemini embedding health probe and reported `HEALTHY` with 2048 dimensions. The owner also completed a cloud Administrator RAG demonstration using a synthetic document: ingestion, Gemini embeddings, retrieval, cited answer generation, then archival of the synthetic draft. Codex did not independently inspect these results. They do not establish full role-chatbot verification or production emergency readiness. The public repository has no cloud Compose or host configuration; exact EC2/EBS, IAM, VPC/security-group, Caddy, backup, and live S3 policy settings were not inspected. Do not infer production configuration from local smoke files. The Common Draft remains inactive, legitimate NGO verification prerequisites remain unresolved, real notification delivery is unverified, and the previously exposed shared PostgreSQL credential remains a deferred security issue; it was not rotated. Keep `resqnet_qa_db` until separately authorized backup and cleanup.

### Migration compatibility for known installations

Verified local revision evidence records `resqnet_db` and `resqnet_qa_db` at
`d71a6c4f208e`; the owner verified all 12 migrations completed for the isolated
Docker smoke database at that time. The current source has 13 revisions with
head `e40f92c7186b`; GitHub Actions verified that revision's migration and
provider-space checks against isolated disposable databases. The deployed cloud
database revision was not independently queried. No other local installation
was reported. External or unreported installations remain unknown.

Four historical revisions are retained under `docs/migration_archive/legacy/`,
outside Alembic's active version directory. They form a separate chain ending
at `f42a1bc23456`. The current 13-revision chain has one head,
`e40f92c7186b`. A legacy-stamped database is not automatically compatible: inspect
its version and schema, do not run the current migration or stamp the current
head, and require a separately reviewed and tested bridge before upgrading.


## Embedding provider operation

NVIDIA remains the default embedding provider. Gemini is optional and requires its own
credential; never put provider credentials in source control. Ingestion and query
retrieval use one configured profile and the existing 2048-dimensional vectors. The
administrator provider switch is permitted only after every active policy version has
a complete matching provider/model embedding set. Cross-provider fallback is disabled.

Use the Administrator Knowledge Base to create or resume a target-provider embedding
set, inspect its READY status and counts, then switch the profile. Original files,
versions, legacy NVIDIA vectors, source locators and citations are retained. Incomplete
sets remain unavailable to retrieval. A failed ingestion may be retried from the same
Administrator page after correcting the provider issue.

For a content-free health classification, run
python -m app.services.embedding_health. This checks configuration only. The optional
--probe sends a synthetic provider request and may incur provider usage; use it only
when explicitly approved. A degraded embedding provider does not disable manual
disaster-response operations.

After changing provider credentials or runtime configuration, reload the affected
application process/container using the normal deployment procedure. Never place a
live key in a command line, log, issue or diagnostic output. Reload FastAPI and
Streamlit after changing container environment settings; the existing chat model
configuration is separate and unchanged.

Migration e40f92c7186b adds provider-scoped sidecar vectors and settings without
changing vector(2048). It backfills only complete historical NVIDIA sets with known
model metadata. Downgrade is refused if provider settings or non-legacy runtime sets
would be discarded. Run migrations only against a verified disposable or approved
deployment target using RESQNET_MIGRATION_DATABASE_URL explicitly.

## Chatbot, refresh-session and safe tracing corrective branch

Owner-reported deployed source revision `92fc145f324c7908924513e8c6cd8b26eab5de7f`
is an ancestor of fetched published master `15956eefd66ef5ad4624d742c729795a15d91e25`;
intervening commits were documentation-only. This is source correspondence based
on owner-reported deployment evidence, not independent container-digest inspection.

The owner-reported probe was empty with `finish_reason=length` at 64 output
tokens and returned nonempty answers with `finish_reason=stop` at 512/2048. The
inspected chatbot binds 800, so this does not prove why five historical
production chat responses were FALLBACK. New response metadata and safe trace
labels distinguish allowlisted provider failure, empty/truncated output,
citation rejection, missing policy evidence and internal draft exclusion. A
truncated chatbot response gets one larger bounded retry. Raw prompts, responses,
exception messages and private records are not recorded. After a separately
approved deployment, inspect only `safe_error` for new turns; old rows remain
unexplained.

Greetings and capability questions use a dedicated deterministic route and
record `DETERMINISTIC_CAPABILITY` as their response source. This does not claim
an LLM call. Emergency-instruction questions use RAG; immediate danger keeps
the existing static emergency response. No reasoning parameter or model switch
was added. Default output caps are chat 1024, RAG/Policy 1024, and Intake 2048,
configurable with bounded `RESQNET_CHAT_MAX_OUTPUT_TOKENS`,
`RESQNET_RAG_MAX_OUTPUT_TOKENS`, and `RESQNET_INTAKE_MAX_OUTPUT_TOKENS`. The
inspected source has direct LLM calls in chatbot, RAG (used by Policy), and
Intake; other agents do not invoke a chat model directly.

For a content-free LangSmith setup check, run `python -m app.core.safe_tracing`.
The output is boolean readiness/key-presence/project-match and confirmation
that automatic SDK tracing switches are disabled; no key or trace content is
printed. Keep explicit tracing off until the owner supplies a key and authorizes
synthetic-only inspection. The new safe outcome labels carry only allowlisted
categories when tracing is configured.

**Browser refresh restoration — feature branch only, not deployed.** The
confirmed cause was that access and refresh tokens lived in Streamlit
`session_state`, which is recreated by a hard browser reload. The
`codex/refresh-auth-persistence` branch adds a browser component and
role-specific `HttpOnly; Secure; SameSite=Strict` refresh cookies. Cookies
are accepted only from exact configured frontend origins; refresh and logout
retain the existing session-digest, expiry, revocation and Administrator MFA
checks. The browser stores no access or refresh token in local/session storage.
The branch is not ready for production until its isolated tests pass and the
approved Caddy route and production environment values are reviewed.

The observed Caddy site currently forwards all public paths to Streamlit at
`127.0.0.1:18501`; the API stays on loopback port 18000. Proposed production
configuration (not applied) is to route only the 12
`/api/auth/browser/{citizen|volunteer|ngo|admin}/{login|refresh|logout}`
paths to the API, stripping the `/api` prefix, and leave all other paths on
Streamlit. Inside the existing Caddy site block, the proposed handler is:

```caddyfile
@browser_auth path /api/auth/browser/citizen/login /api/auth/browser/citizen/refresh /api/auth/browser/citizen/logout /api/auth/browser/volunteer/login /api/auth/browser/volunteer/refresh /api/auth/browser/volunteer/logout /api/auth/browser/ngo/login /api/auth/browser/ngo/refresh /api/auth/browser/ngo/logout /api/auth/browser/admin/login /api/auth/browser/admin/refresh /api/auth/browser/admin/logout
handle @browser_auth {
    uri strip_prefix /api
    reverse_proxy 127.0.0.1:18000
}
handle {
    reverse_proxy 127.0.0.1:18501
}
```

Proposed API environment:

```text
RESQNET_BROWSER_API_URL=https://resqnet-india.duckdns.org/api
RESQNET_FRONTEND_ORIGINS=https://resqnet-india.duckdns.org
RESQNET_BROWSER_AUTH_COOKIE_PATH=/api/auth/browser
```

Before any infrastructure change, back up the current Caddyfile, run
`sudo caddy validate --config /etc/caddy/Caddyfile`, and review the exact
route diff. After separate approval, reload Caddy and verify an unauthenticated
POST to a known browser refresh path returns the API's sanitized 401 (not a
Streamlit page); verify the site still serves Streamlit and no general API path
is proxied. Rollback is restoring the backed-up Caddyfile and reloading Caddy.
Do not expose port 18000 publicly. Browser refresh, invalid-cookie handling,
role isolation, multi-tab behavior, CSRF and logout remain unverified against a
real browser until the isolated suite and later owner-approved deployment
checks succeed.

Admin Management now renders its shared review confirmation once after all tabs.
The NGO page explains that registration evidence review is independent of
representative identity and gates inventory, vehicles and offers. Backend
eligibility remains authoritative.

The focused pytest shutdown stall was traced to the pytest cache provider's
session-finish attempt to create `pytest-cache-files-*` under this Windows
workspace. Faulthandler showed the main thread retrying in `tempfile.mkdtemp`,
with no waiting tracing worker, database connection, or fixture cleanup. Running
with `-p no:cacheprovider` leaves every test enabled and exits cleanly. The
changed-feature suite now reports **28 passed, 0 failed, 0 skipped; exit code 0**
with an in-memory SQLite URL and no database-backed tests.

The owner ran the full suite through the guarded local CI runner against a new
localhost-only ephemeral pgvector container after Codex could not reach that
container. Fresh database checks and nonce identity guards passed. Alembic
upgrade/current checks reached `e40f92c7186b` on `resqnet_ci_app_db` and
`resqnet_test_db`; embedding database acceptance and checkpoint setup passed.
Pytest reported **273 passed, 13 skipped, 0 failed, 0 errors; exit code 0;
52.54s**. The 13 existing skips are private-QA-runner tests guarded on
`.resqnet_qa_agentic_acceptance.py`, which is intentionally absent from this
published checkout. No permanent or QA database was targeted and external
provider credentials were disabled; no live provider calls occurred.

Final checks: in-memory Python compilation passed for the 16 changed Python
source/test files, and `git diff --check` passed. The page-render error message
directs users to check action status before retrying. Secure browser-refresh
restoration remains deferred pending a reviewed same-origin cookie/proxy design.

Codex review follow-up added `safe_error` and `answer_source` to the chatbot
graph state and an invocation-level regression. The focused suite passes after
that correction: **28 passed, 0 failed, 0 skipped; exit code 0**. Hosted GitHub
Actions run `50808784605` on commit `3ece400c47` completed successfully with
**275 passed, 13 skipped, 0 failed, 0 errors**. The 13 existing skips are
private QA-runner checks unavailable in this published checkout. One existing
Node.js 20 action deprecation warning was reported. The latest Codex review
found no major issues. Browser-refresh session restoration remains deferred;
secure re-login behavior is unchanged.
