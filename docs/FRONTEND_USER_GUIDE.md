# ResQNet Streamlit frontend guide

## Local startup

Use the existing project virtual environment and preserve its backend `.env`.
The Streamlit client reads `frontend/.env` when present; it contains only the
FastAPI base URL and must never contain database, NVIDIA, SMTP, JWT or identity
provider secrets.

```powershell
.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload
```

In a second terminal:

```powershell
Copy-Item frontend\.env.example frontend\.env
python -m streamlit run frontend\app.py
```

Set `RESQNET_API_URL` in `frontend/.env` when the API is not listening at
`http://127.0.0.1:8000`. The frontend only calls FastAPI; it never connects to
PostgreSQL directly.

## PostgreSQL credential rotation after diagnostic exposure

Before running further database-connected acceptance tests, rotate the
password for the PostgreSQL role used by the existing backend `DATABASE_URL`.
Do not paste the password into chat, terminal commands, screenshots, logs, or
Git-tracked files.

1. In a trusted local `psql` session, run `\password <database-role>` and enter
   the new password at the hidden prompts. Alternatively, change that role's
   password through DBeaver's role/user editor. Do not put a literal password
   in SQL history or a shell command.
2. Update the existing backend `.env` `DATABASE_URL` with the new password,
   percent-encoding reserved URL characters (for example, use a local Python
   `urllib.parse.quote(password, safe="")` operation without printing either
   value). Preserve the existing host, port, role and database name. Keep the
   frontend environment free of database credentials.
3. Update the saved DBeaver connection password, reconnect, and verify the
   application and DBeaver both connect. Do not run migrations or modify
   database contents as part of credential rotation.
4. Restart any local ResQNet processes and confirm to the operator that
   rotation and both connection checks are complete. Do not send the new
   password as confirmation.

The Batch 11B diagnostic exposed a credential-bearing URL in an uncaught
Psycopg checkpoint-startup exception. Batch 11C now suppresses driver
tracebacks at that boundary and redacts URL credentials, labeled secrets, and
known configured secret values. The operator accepted temporary local
development on the existing connection and will rotate the database password
before cloud deployment. No password is stored in this guide or changed by the
QA runner.

## Isolated manual browser QA

For browser QA that needs synthetic data, use the tracked disposable database
runner rather than the permanent application URL:

```powershell
.venv\Scripts\python.exe scripts\serve_batch11_disposable.py
```

The runner reads the existing backend database configuration only to provision
a uniquely named disposable database, migrates that database, and starts the
API and Streamlit on loopback ports 18000 and 18501 by default. The child
services receive only that disposable database URL. Stop with Ctrl+C; the
runner stops both services and asks the test harness to remove only its exact
tracked database. Confirm `.test-databases.json` is empty after the run. If
cleanup is refused because a connection is still open, preserve the tracked DB
and resolve the connection before retrying harness cleanup. Never change the
runner to target `resqnet_db` or manually drop an untracked database.

The acceptance runner sets `RESQNET_EMAIL_TRANSPORT=CAPTURE`, directs event
metadata into its temporary operator folder, and sets the identity/OTP
providers to `MOCK`. Capture mode never calls SMTP and fails closed if its
capture directory is unavailable. Captures retain event metadata only, not
message bodies or reset/OTP tokens. These settings are local to the disposable
services; normal production SMTP behavior remains unchanged.

The relief form includes structured incident state, district, city/town and
ward fields in addition to the address. The backend remains authoritative:
address-only location has UNKNOWN geographic classification and may require
manual review; it is not silently treated as geographically eligible. A
browser location permission result must be explicitly confirmed as the actual
incident location before it can be used for normal eligibility.

## Docker Compose

The Compose stack runs the API and frontend and deliberately has no PostgreSQL
service. Configure the existing root `.env` so `DATABASE_URL` points from the
API container to the already managed PostgreSQL instance. Set `RESQNET_API_URL`
for the browser-facing Streamlit process only if overriding its Compose default.
Then run:

```powershell
docker compose up --build
```

The API uploads directory is mounted for document persistence. Do not add
database credentials or provider secrets to the frontend environment.

## Portal use

Choose Citizen, Volunteer, NGO or Administrator on the landing page. The
selected role controls which sign-in and registration form is shown. The API's
authenticated `/users/me` response determines actual permissions; choosing a
portal does not grant a role. Administrators use the existing MFA login and
one-time initialization APIs. Do not initialize the permanent administrator
as part of UI testing.

Each signed-in role sees its own navigation, disaster information and chatbot.
Citizens can submit relief requests and emergency reports without relying on
AI availability. Volunteers and NGOs see assignment/offer actions subject to
backend eligibility checks. Administrators can manage disaster operations,
approvals, identity/fraud review and official policy documents. Allocation
approval and dispatch remain distinct authorized operations.

The disaster map uses only coordinates/radii returned by the backend and labels
zones as relative exposure, not a safety guarantee. Browser GPS is requested
only through an explicit user action. Low-bandwidth mode hides map tiles and
shows a compact record table. Emergency guidance states that reporting does
not guarantee dispatch; immediate danger should be directed to emergency number
112 where available.

Chat responses, citations, document permissions and conversation history are
served by the existing Batch 10 APIs. Document ingestion remains operator
triggered; no always-on worker is implied. Batch 12 owns worker supervision,
notification delivery operations and deployment hardening.

## Limitations

The landing and all four role-selection/sign-in entry screens were visually
checked in a browser. Administrator setup was confirmed unavailable in the
initialized isolated app. The complete user journeys, actual login/API writes, MFA
enrollment, browser GPS-to-API persistence, map behavior, mobile viewports,
chatbot turns, document ingestion and Docker networking were not exercised in
this review. AppTest is blocked in this Windows environment before the page
script runs; see the checkpoint and traceability register.
See [Batch 11 traceability](BATCH11_REQUIREMENT_TRACEABILITY.md) and the
[development checkpoint](DEVELOPMENT_CHECKPOINT.md) for evidence and gaps.

Batch 11C later exercised synthetic citizen registration, login, profile
completion, active disaster discovery and the relief form against the tracked
disposable app. An address-only relief submission correctly returned a
manual-review outcome because geographic coordinates were unavailable. A
separate earlier 409 was a valid unsupported-category result caused by the
test disaster's empty supported-category configuration. The UI now presents
allowlisted business guidance and sends structured administrative location
fields. The broader acceptance journeys remain incomplete; see the current
Batch 11C checkpoint before relying on them.

For the retained owner-operated acceptance session, use the [Batch 11D manual
acceptance guide](BATCH11_MANUAL_ACCEPTANCE.md). It covers one-time admin/MFA
setup, disaster configuration, citizen location consent, responder review and
explicit post-test cleanup. The environment uses MOCK identity/OTP providers;
it cannot establish genuine responder verification.

## Local visual assets

The ResQNet mark, hero illustration, and four role icons under
`frontend/assets/` are original SVGs authored for this project. They load from
the repository, require no remote image service, and have no third-party asset
license dependency. The interface uses an illustrated rescue scene rather
than unlicensed disaster photography.
