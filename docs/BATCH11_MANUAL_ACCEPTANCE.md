# ResQNet Batch 11D — Manual Acceptance Environment

This runbook is for the local manual-acceptance environment. The backend uses
one newly created database that is registered by the existing disposable
database harness. It never migrates or seeds `resqnet_db`.

## Start and keep the environment

From the repository root, start the environment:

```powershell
.venv\Scripts\python.exe scripts\serve_batch11_manual_acceptance.py
```

The runner applies the existing Alembic head, initializes PostgreSQL-backed
LangGraph checkpoint tables, provisions the one-time administrator setup
token, and starts FastAPI and Streamlit on loopback. It checks both service
health endpoints before printing the URLs. The Streamlit process receives only
its API URL and operating-system runtime variables; backend database,
NVIDIA, JWT, SMTP and setup-token values are not passed to it.

The runner uses the existing backend database configuration only to create the
tracked disposable database. NVIDIA settings are inherited by the backend
unchanged. Document originals, the operator token, and captured email metadata
are stored under the current Windows account's private local application-data
directory. On Windows, the session directory is ACL-restricted to the current
user, local administrators and SYSTEM; the document store applies the same
project storage protection. Email transport is CAPTURE-only. Identity and OTP
providers are MOCK for this isolated session.

Use the frontend URL printed by the runner, normally
`http://localhost:18501`. The API documentation is normally
`http://localhost:18000/docs`. Both services bind to loopback and are not
exposed to the LAN.

Press Ctrl+C in the runner terminal when you want to stop the services. This
stops FastAPI and Streamlit but deliberately retains the tracked database,
administrator setup file, captured email metadata and document storage. To
resume without resetting data or rerunning migrations:

```powershell
.venv\Scripts\python.exe scripts\serve_batch11_manual_acceptance.py --resume <exact-database-name>
```

Only use the exact disposable database name printed by the runner.

The manual runner never automatically drops its database: a failed first
startup, failed resume, service exit, Ctrl+C, browser disconnection or
unexpected exception stops services while retaining the tracked database and
private files. Destructive cleanup is available only through the separate
operator-confirmed cleanup command below.

Before manual testing and after each accepted testing stage, create a protected
backup and verify restoration in another tracked disposable database:

```powershell
.venv\Scripts\python.exe scripts\manual_acceptance\backup_and_verify.py --database <exact-database-name>
```

The custom-format dump and manifest remain in that session's protected
`backups` folder. The verification database is removed through the harness
only after successful restore and comparison. If verification fails, stop and
retain the targets for inspection.

## Initialize the disposable administrator and MFA

1. Prepare a synthetic-only administrator password in the private local file:

   ```powershell
   .venv\Scripts\python.exe scripts\manual_acceptance\prepare_synthetic_account.py --database <exact-database-name> --email qa.admin.m3@example.com --role ADMIN
   ```

   The helper generates a strong password in the ACL-restricted credential
   file and never prints it. It refuses untracked databases and non-synthetic
   email domains.
2. Open the frontend and choose **Administrator → One-time setup**.
3. Open the private setup-token file path printed by the runner using a local
   text editor. Copy its contents directly into the masked **Operator setup
   token** field. Read the generated password from the private credential file
   locally and enter it into the setup form. Do not paste either value into
   chat, screenshots, shell command arguments, or logs.
4. Enter a synthetic administrator name, email and phone.
5. Add the displayed TOTP secret/URI to an authenticator application, enter the
   current six-digit code, and save the recovery codes offline. The setup token
   is single-use; the UI shows the MFA secret and recovery codes only during
   enrollment.
6. Sign in with the administrator password and a fresh authenticator code.

Do not initialize the permanent administrator in `resqnet_db` as part of this
manual test.

## Create an eligible disaster

In **Administrator → Disasters**:

1. Save a disaster draft. Choose the actual test disaster type and severity,
   set start/end dates, and select every relief category you intend to test
   (for example food, drinking water, medical assistance, shelter, transport,
   evacuation or rescue). An omitted category is correctly rejected for normal
   requests.
2. Select or enter the administrator-confirmed epicentre coordinates. Set
   positive Red, Yellow and Green radii in kilometres, strictly increasing
   (`red < yellow < green`). Save the configuration with a reason.
3. Add the affected administrative area. Use consistent state, district,
   city/town, ward/locality and optional PIN values; citizens must provide
   matching location details. Do not use illustrative sample coordinates as
   operational facts.
4. Review the saved configuration and activate the disaster. Activation is
   denied until required location, zone and affected-area configuration is
   valid. Red/Yellow/Green are relative exposure classifications, not safety
   guarantees.

## Citizen relief and localhost GPS

The browser Geolocation API is supported on the secure `localhost` origin.
Open the app at `http://localhost:18501` (not a remote LAN hostname). In the
citizen relief form, select **Use current location**, press the component's
**Use my current location** button, allow the browser's location prompt, and
confirm that the returned point is the incident location. Location is requested
only after that click and is not continuously tracked. Then select the active
disaster and a supported category, enter structured administrative location
fields matching the affected area, and submit. GPS accuracy depends on the
browser/device; a denied, stale or uncertain location may be routed to manual
review. Use Emergency SOS for reports requiring review; submission does not
guarantee dispatch.

The app does not emulate device GPS. Permission and coordinate acquisition are
performed by your browser/device when you initiate the action.

## Volunteer and NGO registration/review

1. Register through the Volunteer or NGO portal using test accounts and
   contact details you control. Keep account passwords local and unique.
2. Volunteers should complete their qualifications, skills and operational
   areas. NGOs should provide their organization registration details,
   operational areas and authorized representative contact information.
3. Sign into the administrator portal and review each application in the
   appropriate volunteer, organization and identity-review queues. Approve
   only information you have actually validated. Verify contact/registration
   requirements and qualifications before declaring an account operational.
4. This acceptance runner intentionally uses MOCK identity and OTP providers.
   A MOCK identity result cannot be promoted to genuine VERIFIED status, and
   the application will block assignments/offers that require real identity
   verification. Do not bypass this rule or describe mock checks as genuine.
   The UI can still be used to inspect pending/review states. Allocation tests
   requiring verified responders need the authorized non-MOCK verification
   provider configured and approved; no provider credentials are changed by
   this runner.

### Owner-managed manual-acceptance accounts

Each browser tab is a separate Streamlit session. Signing in as one role in one
tab does not authenticate another tab; use separate tabs for Administrator,
Volunteer and NGO operations. Reloading or leaving a session can require signing
in again in that tab.

The previous M3 database was deleted by a failed resume cleanup bug and has no
available PostgreSQL dump. Its accounts cannot be recovered from that database.
The operator now chooses and manages all account passwords directly through the
normal browser registration and sign-in forms. Legacy automated synthetic
password, recovery, and administrator API helpers are disabled. Do not create or
store synthetic passwords in repository or local QA credential JSON files.

This acceptance runner intentionally uses MOCK identity and OTP providers. A
MOCK identity result is not genuine identity verification. Any approved
disposable-only eligibility fixture must be labeled `SYNTHETIC QA ONLY`, retain
the original MOCK evidence, and never be described as real verification.

## After manual testing

When you are finished, stop the runner with Ctrl+C. Keep the database until you
have reviewed any records, documents and email-capture metadata you need. After
you explicitly approve cleanup, run:

```powershell
.venv\Scripts\python.exe scripts\cleanup_batch11_manual_acceptance.py --database <exact-database-name>
```

The cleanup command checks that the exact database is harness-tracked, the
matching private session directory exists, and the recorded API/UI ports are
stopped. It then asks you to type the exact database name before dropping only
that disposable database through the harness and removing only its matching
private session directory. If the checks fail, it preserves the target.
