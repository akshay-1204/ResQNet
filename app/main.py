
from fastapi import FastAPI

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

app = FastAPI(
    title="ResQNet",
    description="AI-Powered Disaster Relief & Resource Coordination System",
    version="1.0.0"
)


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

@app.get("/")
def home():
    return {
        "message": "Welcome to ResQNet API",
        "status": "Running"
    }

