# ResQNet development instructions

## Project structure

- `app/` contains the FastAPI application, SQLAlchemy models, services, agents,
  and LangGraph workflows.
- `frontend/` contains the Streamlit application and role-specific pages.
- `alembic/versions/` is the active migration chain. Historical legacy
  revisions are archived under `docs/migration_archive/legacy/` and are not
  loaded by Alembic.

## Database and migrations

- Never run tests or experiments against `resqnet_db` or `resqnet_qa_db`.
- Database-backed tests must use an explicitly verified disposable database.
  Several restored legacy integration tests target `resqnet_test_db` and check
  the live database identity before writing. Do not run them unless that target
  has been separately provisioned and verified; do not create, reset, truncate,
  or drop databases from ad hoc test code.
- Migrations require an explicit `RESQNET_MIGRATION_DATABASE_URL`. Do not
  weaken this safeguard or infer a migration target from the application URL.
- The active chain has one head, `d71a6c4f208e`. Add future schema changes as
  normal Alembic revisions and verify a single head.
- Automatic upgrades from the archived legacy chain are unsupported. Do not
  stamp a legacy database to the current head; require an inspected and tested
  compatibility plan.

## Secrets and external services

- Never commit `.env`, `.env.docker`, `.local-secrets/`, database backups,
  private uploads, credentials, tokens, or owner-specific machine paths.
- Keep `.env.example` limited to safe placeholders. Never print secret values
  in diagnostics, exceptions, tests, or documentation.
- Tests must use local document storage and captured or mocked notifications.
  Do not send real email or SMS, write production S3 objects, or enable external
  tracing of private test content.

## Application and workflow safety

- Preserve authentication, RBAC, MFA, identity-verification provenance,
  location-consent checks, geographic eligibility, human approval, and
  transactional allocation rules.
- AI workflows may recommend actions; only authorized human workflows may
  approve, reserve, allocate, assign, dispatch, or confirm delivery.
- Label synthetic data as QA-only. Do not fabricate identity, NGO registration,
  responder eligibility, inventory, delivery, or official policy evidence.

## Local development and verification

- Install backend dependencies from `requirements.txt` and Streamlit
  dependencies from `frontend/requirements.txt` in the project virtual
  environment.
- Local API and Streamlit ports are `18000` and `18501`.
- Docker smoke uses the ignored `.env.docker` override and a dedicated smoke
  database. Both application and migration URLs must target that database;
  run `alembic upgrade head` only after verifying the target.
- Prefer focused tests for changed behavior. Run database-backed tests only
  with a verified disposable database. Do not claim unrun tests passed.
- Do not push, deploy, modify production data, or rotate credentials without
  explicit owner authorization.
