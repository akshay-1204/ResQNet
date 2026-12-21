# ResQNet / ResQAI

ResQNet is a disaster-relief coordination demo and local development project with
a FastAPI backend, a Streamlit interface, PostgreSQL/pgvector storage, and a
LangGraph-based AI Supervisor. AI recommendations require authorized human review
before allocation.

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

- **Local Docker smoke deployment — owner-verified earlier:** the API and
  Streamlit containers became healthy, the then-current 12 migrations applied
  to a dedicated smoke database, and browser access was checked. This was not a
  smoke run of the current 13-revision source. Current migration acceptance is
  from the isolated hosted CI service below. The local Compose file is not the
  cloud deployment manifest.
- **AWS public deployment — owner-reported:** the application is deployed at
  [resqnet-india.duckdns.org](https://resqnet-india.duckdns.org). The reported
  deployment revision, `92fc145f324c7908924513e8c6cd8b26eab5de7f`, is the
  current public `master` commit. The public host did not resolve from the
  verification environment, so live availability and runtime revision were
  not independently confirmed here.
- **Hosted regression CI — verified:** the post-merge master run completed
  **247 passed, 13 skipped, 0 failed**. The skips are private QA-runner checks
  whose runner is not in the public repository. CI includes isolated PostgreSQL
  migration and embedding-provider acceptance checks.
- **Critical operational lifecycle — verified in isolated synthetic QA:** a
  synthetic request completed approval, reservation, responder assignment,
  dispatch and delivery reconciliation using QA-only data and captured
  notifications. This does not establish eligibility or readiness for real
  responders, organizations or emergency operations.
- **Knowledge base — technically verified with limits:** role-specific active
  internal policies support retrieval and citations. The Common Draft remains
  inactive pending content revision; internal policies are not official
  disaster guidance.
- **Provider and RAG evidence — owner-reported / owner-verified:** after the
  Gemini REST correction was deployed to EC2, the owner ran a live Gemini
  embedding health probe and reported **HEALTHY, 2048 dimensions**. The owner
  also completed a cloud Administrator RAG demonstration using a synthetic
  document: ingestion, Gemini embedding, retrieval, cited answer generation,
  and later archival of the synthetic draft. Codex did not independently inspect
  these cloud results. They do not establish full role-chatbot verification or
  production emergency readiness. Live SMTP delivery and public emergency
  dispatch remain unverified; NVIDIA embedding previously reported a timeout.

ResQNet is a demo and development project, not an operational emergency dispatch
service. Do not use it for real-world emergency response without further
validation, security review, approved policy content and deployment hardening.

### Architecture and cloud deployment scope

The application uses FastAPI for authenticated business APIs, Streamlit for the
four role portals, PostgreSQL with pgvector for operational and retrieval data,
LangGraph for conditional specialist workflows and persistent human-approval
checkpoints, and 2048-dimensional embeddings. NVIDIA remains the default
embedding provider; Gemini is optional. The application supports private
original-document storage through local storage or S3.

The owner reports the public AWS deployment is served over HTTPS at the URL
above. The public repository does not contain the operator's cloud Compose
files or host configuration. Exact EC2/EBS sizing, IAM instance-role policies,
VPC and security-group rules, Caddy configuration, backup destination and
retention, and live S3 bucket policy were not independently inspected. Do not
infer or copy production settings from the local Docker smoke configuration.
Use the [AWS setup guide](docs/ResQNet_AWS_Setup_Guide.pdf) for its generic
setup guidance; it is not evidence that each listed cloud component is deployed
with a particular configuration.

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
Browser sign-in uses `RESQNET_BROWSER_API_URL`, which must be reachable from
the user's browser (the local default is `http://127.0.0.1:18000`). The API
accepts browser authentication only from the exact origins in
`RESQNET_FRONTEND_ORIGINS`. Refresh credentials are role-specific,
`HttpOnly; Secure; SameSite=Strict` cookies; access tokens remain transient
in Streamlit's server session. The browser never stores either credential in
local or session storage. Administrator sign-in and refresh retain the existing
MFA checks.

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
