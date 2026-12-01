# ResQNet / ResQAI

ResQNet is a local disaster-relief coordination application with a FastAPI backend,
a Streamlit interface, PostgreSQL/pgvector storage, and a LangGraph-based AI
Supervisor. AI recommendations require authorized human review before allocation.

## Platform overview

ResQNet provides role-based workflows for citizens, volunteers, NGOs and
administrators. The FastAPI service owns authorization and operational rules;
the Streamlit application provides the user interface. PostgreSQL stores
accounts, operational records and pgvector-backed knowledge-base content.

### Implemented capabilities

- Citizens can submit and track relief requests and access emergency guidance.
- Volunteers can manage disaster-specific availability and view assignments
  when their account meets the required verification and eligibility checks.
- NGOs can manage organization resources and offers after required verification.
- Administrators can manage disasters, review requests, verify responders,
  review AI proposals and manage knowledge-base documents.
- The LangGraph Supervisor uses conditional specialist-agent workflows. Its
  recommendations remain subject to authorized human review and backend
  validation before allocation.
- Role-filtered RAG uses PostgreSQL pgvector, document permissions and source
  citations. Private document storage supports local storage and private S3.

### Verification status and limitations

- **Local Docker smoke deployment — verified:** the API and Streamlit
  containers became healthy, the 12 current Alembic revisions applied to a
  dedicated smoke database, and browser access was checked. Docker is a local
  smoke configuration; AWS deployment has not been performed.
- **Critical operational lifecycle — verified in isolated synthetic QA:** a
  synthetic request completed approval, reservation, responder assignment,
  dispatch and delivery reconciliation using QA-only data and captured
  notifications. This does not establish eligibility or readiness for real
  responders, organizations or emergency operations.
- **Knowledge base — technically verified with limits:** role-specific active
  internal policies support retrieval and citations. The Common Draft remains
  inactive pending content revision; internal policies are not official
  disaster guidance.
- **External services — limited:** live provider integrations have been checked
  where documented, but live SMTP delivery and public emergency dispatch are
  not verified. No production AWS deployment or production-readiness review has
  been completed.

ResQNet is a local MVP and development project, not an operational emergency
dispatch service. Do not use it for real-world emergency response without
further validation, security review, approved policy content and deployment
hardening.

## Local setup

Prerequisites: Python 3.12, PostgreSQL with the pgvector extension, and an existing
initialized ResQNet database. From the project root on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -r frontend/requirements.txt
Copy-Item .env.example .env
```

Edit `.env` locally with your own database connection, JWT secret, and any NVIDIA
or SMTP settings you intend to use. Never commit the file or real credentials.
The local frontend uses `RESQNET_API_URL`, defaulting to `http://127.0.0.1:18000`.
Docker Compose overrides this with its internal API service address.

The Alembic chain starts with the V2 schema and builds application tables in a
new database. Before migration, create the database and make sure PostgreSQL has
pgvector available to the migration role. Alembic requires an explicit
`RESQNET_MIGRATION_DATABASE_URL`; application databases named `resqnet_db` also
require an explicit one-process `RESQNET_ALLOW_APPLICATION_MIGRATION=1` setting.
LangGraph checkpoint tables are initialized separately by `PostgresSaver.setup()`.
See `docs/MVP_RUNBOOK.md` for the safe setup sequence and target checks.

Start the API from the project root:

```powershell
uvicorn app.main:app --reload --port 18000
```

In another terminal, from the project root, start Streamlit on the matching
local port:

```powershell
streamlit run frontend/app.py --server.port 18501
```

Use the standard sign-in form for administrators and staff. Citizen, volunteer
and organization applications have public entry points; volunteers and
organizations require administrator verification for their relevant operations.

## Local Docker smoke deployment

Docker Compose is configured for a local smoke environment, not a public
deployment. Before starting it, create a separate smoke database; never point
the Docker override at `resqnet_db` or `resqnet_qa_db`. Keep the ignored
`.env.docker` file private. It supplies both `RESQNET_DOCKER_DATABASE_URL` and
`RESQNET_MIGRATION_DATABASE_URL`, and both must identify the same smoke database
through `host.docker.internal`. Use a database role with only the permissions
needed on that database.

The migration URL is deliberately explicit. `alembic/env.py` refuses to infer
its target from the application URL. From the project root, verify the Compose
configuration, build the images, apply migrations only to the smoke database,
and verify the resulting Alembic revision:

```cmd
docker compose --env-file .env.docker config --quiet
docker compose --env-file .env.docker build
docker compose --env-file .env.docker run --rm api alembic upgrade head
docker compose --env-file .env.docker run --rm api alembic current
docker compose --env-file .env.docker up -d
docker compose --env-file .env.docker ps
```

The local Compose ports are bound to loopback: FastAPI on port `18000` and
Streamlit on port `18501`. The frontend waits for the API health check. The
owner verified the local smoke deployment, all 12 migrations, container health
and browser access. Docker smoke mode uses local document storage and captured
email; it does not verify AWS deployment or production delivery.

## Tests and database safety

Database-backed tests require an explicitly verified disposable database.
Several restored integration tests target `resqnet_test_db` and check the live
database identity before writing; no test database is provisioned automatically.
Do not run database-backed tests until the target has been separately verified
as disposable. Never direct tests at `resqnet_db` or `resqnet_qa_db`.

```powershell
python -m pytest -q
python -m compileall -q app frontend tests alembic
```

NVIDIA integration requires configured credentials. Automated tests may mock AI
and SMTP; manual email submission does not guarantee inbox delivery. See
`docs/DEVELOPMENT_CHECKPOINT.md` and `docs/MVP_RUNBOOK.md` for verified results,
role access, onboarding, database safety, and remaining manual UI checks.

For a service inventory, role use cases and workflow diagrams, see `service.md`.
