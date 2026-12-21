
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pathlib import Path
from dotenv import load_dotenv

# Load the single project-root environment file before route imports initialize
# database, JWT, SMTP, and provider clients. Manual-acceptance harness settings
# are never required for ordinary application startup.
load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

# Disable implicit payload tracing before importing route graphs. ResQNet uses
# only its explicit allowlisted operational spans when tracing is enabled.
from app.core.safe_tracing import disable_automatic_tracing
disable_automatic_tracing()

from app.api.routes.users import router as users_router
from app.api.routes.organizations import router as organizations_router
from app.api.routes.citizens import router as citizens_router
from app.api.routes.volunteers import router as volunteers_router
from app.api.routes.vehicles import router as vehicles_router
from app.api.routes.disasters import router as disasters_router
from app.api.routes.shelters import router as shelters_router
from app.api.routes.resources import router as resources_router
from app.api.routes.inventory import router as inventory_router
from app.api.routes.relief_requests import router as relief_requests_router
from app.api.routes.allocations import router as allocations_router
from app.api.routes.approvals import router as approvals_router
from app.api.routes.documents import router as documents_router
from app.api.routes.agent_runs import router as agent_runs_router
from app.api.routes.audit_logs import router as audit_logs_router
from app.api.routes.rag import router as rag_router
from app.api.routes.location import router as location_router
from app.api.routes.supervisor import router as supervisor_router
from app.api.routes.notifications import router as notifications_router
from app.api.routes.auth import router as auth_router
from app.api.routes.identity import router as identity_router
from app.api.routes.emergency_reports import router as emergency_reports_router
from app.api.routes.chatbot import router as chatbot_router
from app.core.browser_auth import browser_auth_origins

app = FastAPI(
    title="ResQNet",
    description="AI-Powered Disaster Relief & Resource Coordination System",
    version="1.0.0"
)

# The Streamlit browser component uses credentialed fetch only for the narrow
# browser login/refresh/logout routes. Keep an exact origin allowlist; never
# enable wildcard origins with credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(browser_auth_origins()),
    allow_credentials=True,
    allow_methods=["POST"],
    allow_headers=["Content-Type"],
    max_age=300,
)


@app.exception_handler(RequestValidationError)
async def privacy_safe_validation_error(_request, exc: RequestValidationError):
    # Pydantic's default 422 response includes submitted values, which could
    # echo identity numbers, OTPs, or secrets rejected by a strict schema.
    safe_errors = [
        {"loc": error.get("loc", ()), "msg": error.get("msg", "Invalid value"), "type": error.get("type", "value_error")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": safe_errors})


# Existing API routers
app.include_router(users_router)
app.include_router(organizations_router)
app.include_router(citizens_router)
app.include_router(volunteers_router)
app.include_router(vehicles_router)
app.include_router(disasters_router)
app.include_router(shelters_router)
app.include_router(resources_router)
app.include_router(inventory_router)
app.include_router(relief_requests_router)
app.include_router(allocations_router)
app.include_router(approvals_router)
app.include_router(documents_router)
app.include_router(agent_runs_router)
app.include_router(audit_logs_router)

# RAG API router
app.include_router(rag_router)
# Location Agent API router
app.include_router(location_router)
app.include_router(supervisor_router)
app.include_router(notifications_router)
app.include_router(auth_router)
app.include_router(identity_router)
app.include_router(emergency_reports_router)
app.include_router(chatbot_router)

@app.get("/")
def home():
    return {
        "message": "Welcome to ResQNet API",
        "status": "Running"
    }

