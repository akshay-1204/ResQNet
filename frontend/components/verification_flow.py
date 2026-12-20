"""Frontend status choices that mirror the backend's allowed review transitions."""

VOLUNTEER_REVIEW_TRANSITIONS = {
    "PENDING": ("UNDER_REVIEW", "ON_HOLD", "REJECTED"),
    "UNDER_REVIEW": ("ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"),
    "ON_HOLD": ("UNDER_REVIEW", "REJECTED", "SUSPENDED"),
    "VERIFIED": ("UNDER_REVIEW", "SUSPENDED"),
    "REJECTED": ("UNDER_REVIEW",),
    "SUSPENDED": ("UNDER_REVIEW",),
}

ORGANIZATION_REVIEW_TRANSITIONS = {
    "PENDING": ("UNDER_REVIEW", "ON_HOLD", "REJECTED"),
    "UNDER_REVIEW": ("ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"),
    "ON_HOLD": ("UNDER_REVIEW", "REJECTED", "SUSPENDED"),
    "VERIFIED": ("UNDER_REVIEW", "SUSPENDED"),
    "REJECTED": ("UNDER_REVIEW",),
    "SUSPENDED": ("UNDER_REVIEW",),
}

IDENTITY_REVIEW_TRANSITIONS = {
    "PENDING": ("UNDER_REVIEW", "ON_HOLD", "REJECTED"),
    "UNDER_REVIEW": ("ON_HOLD", "VERIFIED", "REJECTED", "SUSPENDED"),
    "ON_HOLD": ("UNDER_REVIEW", "REJECTED", "SUSPENDED"),
    "REJECTED": ("UNDER_REVIEW",),
    "VERIFIED": ("UNDER_REVIEW", "SUSPENDED"),
    "SUSPENDED": ("UNDER_REVIEW",),
}

REVIEW_ACTION_LABELS = {
    "UNDER_REVIEW": "Move to under review",
    "ON_HOLD": "Keep on Hold",
    "VERIFIED": "Approve",
    "REJECTED": "Reject",
    "SUSPENDED": "Suspend",
}


def review_action_label(status: str) -> str:
    """Present a clear decision label while retaining backend status values."""
    normalized = str(status or "").upper()
    return REVIEW_ACTION_LABELS.get(normalized, normalized.replace("_", " ").title())


def organization_approval_blockers(organization: dict) -> tuple[str, ...]:
    """Mirror known NGO approval prerequisites for the UI; the API remains authoritative."""
    blockers = []
    if str(organization.get("identity_verification_status") or "PENDING").upper() != "VERIFIED":
        blockers.append("Representative identity verification is incomplete")
    if str(organization.get("representative_phone_verification_status") or "UNVERIFIED").upper() not in {"MANUAL", "PROVIDER"}:
        blockers.append("Representative phone control lacks genuine manual or provider verification")
    if str(organization.get("contact_verification_status") or "UNVERIFIED").upper() not in {"MANUAL", "PROVIDER"}:
        blockers.append("Organization contact phone lacks genuine manual or provider verification")
    if str(organization.get("registration_verification_status") or "PENDING").upper() != "VERIFIED":
        blockers.append("Organization registration review is incomplete")
    return tuple(blockers)


def volunteer_review_options(current_status: str) -> tuple[str, ...]:
    return VOLUNTEER_REVIEW_TRANSITIONS.get(str(current_status or "").upper(), ())


def organization_review_options(current_status: str) -> tuple[str, ...]:
    return ORGANIZATION_REVIEW_TRANSITIONS.get(str(current_status or "").upper(), ())


def identity_review_options(current_status: str, *, is_mock: bool = False) -> tuple[str, ...]:
    options = IDENTITY_REVIEW_TRANSITIONS.get(str(current_status or "").upper(), ())
    return tuple(value for value in options if not (is_mock and value == "VERIFIED"))


def organization_decision_options(organization: dict) -> tuple[str, ...]:
    """Return review transitions while hiding approval until prerequisites pass."""
    options = organization_review_options(organization.get("verification_status", "PENDING"))
    if organization_approval_blockers(organization):
        return tuple(status for status in options if status != "VERIFIED")
    return options


def pending_volunteer_review_status(status: str) -> bool:
    return str(status or "").upper() in {"PENDING", "UNDER_REVIEW", "ON_HOLD"}
