"""Stable public portal contracts, independent of user-controlled UI state."""

PUBLIC_PORTAL_ROLES = frozenset({"CITIZEN", "VOLUNTEER", "NGO", "ADMIN"})
ROLE_ALIASES = {"ORGANIZATION": "NGO"}
PORTAL_PAGES = {
    "CITIZEN": ("Overview", "Active disasters", "Disaster map", "Request relief", "Emergency SOS", "My requests", "Nearby shelters", "AI Safety Assistant", "Notifications", "Digital identity", "My profile"),
    "VOLUNTEER": ("Overview", "Active disasters", "Skills and qualifications", "Availability", "My assignments", "AI Field Assistant", "Notifications", "Digital identity", "My profile"),
    "NGO": ("Overview", "Active disasters", "Inventory and vehicles", "Support offers", "Affiliated volunteers", "Assignments and delivery", "AI NGO Assistant", "Notifications", "Digital identity", "My profile"),
    "ADMIN": ("Overview", "Disasters", "Disaster map", "Citizens and organizations", "Volunteer management", "Resources and inventory", "Shelters", "Relief requests", "Emergency reports", "AI Supervisor", "Human approvals", "Allocations and dispatch", "Identity review", "Fraud review", "Documents and knowledge base", "AI Copilot", "Monitoring and audit", "Notifications", "Settings"),
}


def normalize_public_role(role: object) -> str:
    normalized = str(role or "").strip().upper()
    return ROLE_ALIASES.get(normalized, normalized)


def portal_for_role(role: object) -> str | None:
    names = {"CITIZEN": "Citizen", "VOLUNTEER": "Volunteer", "NGO": "NGO", "ADMIN": "Administrator"}
    return names.get(normalize_public_role(role))


def pages_for_role(role: object) -> tuple[str, ...]:
    return PORTAL_PAGES.get(normalize_public_role(role), ())


def login_failure_message(role: object) -> str:
    """Keep auth failures generic without implying public-role MFA."""
    if normalize_public_role(role) == "ADMIN":
        return "Email, password, or authenticator code is incorrect."
    return "Email or password is incorrect."
