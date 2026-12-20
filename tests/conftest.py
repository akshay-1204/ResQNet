"""Reusable, disposable ResQNet V2 test identity helpers.

These helpers create ordinary synthetic rows in the caller's test session.
They do not connect to a database, grant operational eligibility, or bypass
request/location checks. API tests that need authentication can issue the
same session-backed tokens as the application without contacting an external
identity provider.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.models.models import (
    AdminMFACredential,
    AuditLog,
    IdentityVerification,
    IdentityVerificationEvent,
    User,
)


def make_test_user(db, role: str, *, name: str | None = None) -> User:
    """Add one uniquely named synthetic actor to the caller-owned session."""
    suffix = uuid4().hex[:12]
    normalized_role = role.upper()
    if normalized_role not in {
        "ADMIN", "CITIZEN", "VOLUNTEER", "ORGANIZATION",
        "RELIEF_COORDINATOR",
    }:
        raise ValueError("Unsupported synthetic test role")

    user = User(
        full_name=name or f"Synthetic {normalized_role} {suffix}",
        email=f"resqnet-test-{suffix}@example.com",
        phone=f"9{int(suffix[:8], 16) % 1000000000:09d}",
        hashed_password="test-only-not-for-login",
        role=normalized_role,
        is_active=True,
    )
    db.add(user)
    db.flush()

    if normalized_role == "ADMIN":
        # A confirmed test credential satisfies the application's MFA
        # enrollment gate. No real TOTP secret or recovery code is used.
        db.add(AdminMFACredential(
            user_id=user.id,
            secret_ciphertext="test-only-no-secret",
            confirmed_at=datetime.now(timezone.utc),
            recovery_code_digests=[],
        ))
        db.flush()
    return user


def session_bearer_headers(db, user: User) -> dict[str, str]:
    """Return a real application-issued access token backed by AuthSession.

    Administrator issuance represents a completed MFA step in this isolated
    fixture by requiring the confirmed test credential above. This is not a
    replacement for production authentication and does not weaken guards.
    """
    from app.services.auth import create_token_pair

    pair = create_token_pair(
        db,
        user,
        admin_mfa_verified=user.role.upper() == "ADMIN",
    )
    return {"Authorization": f"Bearer {pair['access_token']}"}


def record_synthetic_manual_identity_review(db, user: User, reviewer: User) -> None:
    """Add an explicitly synthetic MANUAL review record for eligibility tests.

    The fixture models an authorized decision made in a disposable test
    database. It contains no identity number, provider result, or real-person
    evidence and must not be reused outside tests.
    """
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    verification = IdentityVerification(
        user_id=user.id,
        provider="MANUAL_TEST_FIXTURE",
        identity_type="ALTERNATIVE",
        method="MANUAL",
        purpose="Synthetic eligibility fixture only",
        consented_at=now,
        status="VERIFIED",
        is_mock=False,
        result_metadata={"fixture": "SYNTHETIC_TEST_ONLY"},
        under_review_at=now,
        reviewed_by_id=reviewer.id,
        administrator_remarks="Synthetic test fixture; not real identity evidence.",
        verified_at=now,
        retention_until=now + timedelta(days=1),
    )
    db.add(verification)
    db.flush()
    db.add(IdentityVerificationEvent(
        verification_id=verification.id,
        actor_user_id=reviewer.id,
        from_status="UNDER_REVIEW",
        to_status="VERIFIED",
        action="MANUAL_VERIFICATION",
        remarks="Synthetic test fixture; no real identity evidence.",
    ))
    user.phone_verified_at = now
    db.add(AuditLog(
        user_id=reviewer.id,
        action="RESPONDER_PHONE_MANUALLY_VERIFIED",
        entity_type="USER",
        entity_id=user.id,
        description="Synthetic phone-control fixture for isolated tests.",
    ))
    db.flush()


def make_supervisor_result(
    request_id: int,
    *,
    request_status: str = "SUBMITTED",
    people_count: int = 3,
    shelter_id: int | None = None,
    shelter_total_capacity: int | None = None,
    shelter_current_occupancy: int = 0,
    volunteer_id: int | None = None,
    vehicle_id: int | None = None,
    resource_recommendations: list | None = None,
):
    """Build a typed, deterministic Supervisor result for route tests."""
    from app.schemas.allocation_agent import (
        AllocationAgentResult,
        AllocationShelterRecommendation,
        AllocationVolunteerRecommendation,
    )
    from app.schemas.location import LocationResult
    from app.schemas.policy_agent import PolicyAgentResult
    from app.schemas.resource_agent import ResourceAgentResult
    from app.schemas.shelter_agent import ShelterAgentResult
    from app.schemas.supervisor_agent import SupervisorAgentResult
    from app.schemas.volunteer_agent import VolunteerAgentResult

    shelter = (
        AllocationShelterRecommendation(
            shelter_id=shelter_id,
            shelter_name="Synthetic test shelter",
            total_capacity=max(shelter_total_capacity or people_count, people_count),
            current_occupancy=shelter_current_occupancy,
            required_spaces=people_count,
            available_capacity_snapshot=max(
                (shelter_total_capacity or people_count) - shelter_current_occupancy,
                people_count,
            ),
            reason="Controlled eligible test recommendation",
        )
        if shelter_id is not None else None
    )
    volunteer = (
        AllocationVolunteerRecommendation(
            volunteer_id=volunteer_id,
            verification_status="VERIFIED",
            availability_status="AVAILABLE",
            available_capacity=1,
            reason="Controlled eligible test recommendation",
        )
        if volunteer_id is not None else None
    )
    return SupervisorAgentResult(
        request_id=request_id,
        request_status=request_status,
        location=LocationResult(
            requested_location="Synthetic confirmed test location",
            current_zone="RED",
            location_uncertain=False,
            eligibility_status="ELIGIBLE",
        ),
        shelter=ShelterAgentResult(request_id=request_id, people_count=people_count),
        resource=ResourceAgentResult(request_id=request_id, people_count=people_count),
        volunteer=VolunteerAgentResult(request_id=request_id),
        allocation=AllocationAgentResult(
            request_id=request_id,
            people_count=people_count,
            request_status=request_status,
            resources=resource_recommendations or [],
            shelter=shelter,
            volunteer=volunteer,
            vehicle_recommendations=(
                [{"vehicle_id": vehicle_id, "cargo_capacity_kg": 100.0}]
                if vehicle_id is not None else []
            ),
            recommendation_summary="Controlled synthetic recommendation for human review.",
        ),
        policy=PolicyAgentResult(
            request_id=request_id,
            question="Is there an applicable reviewed test policy?",
            answer="No applicable policy evidence is included in this fixture.",
            evidence_found=False,
        ),
        policy_evidence_status="NOT_FOUND",
        recommendation_summary="Controlled synthetic recommendation for human review.",
        executed_agents=["LOCATION", "RESOURCE", "VOLUNTEER", "ALLOCATION"],
        requires_human_approval=True,
    )
