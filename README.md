# ResQNet / ResQAI

ResQNet is a local disaster-relief coordination application with a FastAPI backend,
a Streamlit interface, PostgreSQL/pgvector storage, and a LangGraph-based AI
Supervisor. AI recommendations require authorized human review before allocation.

## Local setup

Prerequisites: Python 3.12, PostgreSQL with the pgvector extension, and an existing
initialized ResQNet database. From the project root on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env` locally with your own database connection, JWT secret, and any NVIDIA
or SMTP settings you intend to use. Never commit the file or real credentials.
The frontend uses `RESQNET_API_URL`, defaulting to `http://127.0.0.1:8000`.

**Database setup limitation:** the initial Alembic revision is a baseline for an
existing schema and does not create all application tables in a fresh database.
Do not assume `alembic upgrade head` alone initializes an empty database. See
`docs/MVP_RUNBOOK.md` for migration and checkpoint provisioning guidance, and
verify the target database before applying schema changes.

Start the API from the project root:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In another terminal, start Streamlit from the frontend directory so its theme
configuration is loaded:

```powershell
cd frontend
..\.venv\Scripts\python.exe -m streamlit run app.py
```

Use the standard sign-in form for administrators and staff. Citizen, volunteer
and organization applications have public entry points; volunteers and
organizations require administrator verification for their relevant operations.

## Tests and database safety

Use the dedicated `resqnet_test_db` for integration-test writes. Verify the
connected database name before running tests. The test database must already have
the required application schema, pgvector and checkpoint tables. Some existing
checkpoint tests persist isolated checkpoint records in that test database.

```powershell
python -m pytest -q
python -m compileall -q app frontend tests alembic
```

NVIDIA integration requires configured credentials. Automated tests may mock AI
and SMTP; manual email submission does not guarantee inbox delivery. See
`docs/DEVELOPMENT_CHECKPOINT.md` and `docs/MVP_RUNBOOK.md` for verified results,
role access, onboarding, database safety, and remaining manual UI checks.
