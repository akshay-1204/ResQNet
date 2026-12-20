
from sqlalchemy import Column, Integer, BigInteger, Identity, String, Text, Boolean, DateTime, JSON, ForeignKey, CheckConstraint, func, Float, UniqueConstraint, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector
from sqlalchemy import Sequence, event


from app.database.database import Base


# 1. USERS

class User(Base):
    __tablename__ = "users"

    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=True, index=True)
    full_name = Column(String(100), nullable=False)
    email = Column(String(150), unique=True, nullable=False)
    phone = Column(String(20), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    phone_verified_at = Column(DateTime(timezone=True), nullable=True)
    preferences = Column(JSONB, nullable=False, server_default="{}")
    created_at = Column(DateTime, server_default=func.now())

    citizen_profiles = relationship("Citizen", back_populates="user")
    volunteer_profiles = relationship("Volunteer", back_populates="user", foreign_keys="Volunteer.user_id")
    managed_shelters = relationship("Shelter", back_populates="manager")
    approved_allocations = relationship("Allocation", back_populates="approver")
    approval_decisions = relationship("ApprovalRequest", back_populates="approver")
    uploaded_documents = relationship("Document", back_populates="uploader")
    audit_logs = relationship("AuditLog", back_populates="user")


# Keep the public single-administrator invariant in PostgreSQL as well as in
# the initialization service. This protects against direct SQL and races.
Index(
    "uq_users_single_administrator",
    func.upper(User.role),
    unique=True,
    postgresql_where=func.upper(User.role) == "ADMIN",
)


# 2. ORGANIZATIONS

class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("verification_status IN ('PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED')", name="ck_organizations_verification_status"),
        CheckConstraint("identity_verification_status IN ('PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED')", name="ck_organizations_identity_status"),
        CheckConstraint("registration_verification_status IN ('PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED')", name="ck_organizations_registration_status"),
    )

    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    name = Column(String(150), nullable=False)
    registration_number = Column(String(100), unique=True, nullable=True)
    description = Column(Text, nullable=True)
    address = Column(Text, nullable=False)
    contact_email = Column(String(150), nullable=False)
    contact_phone = Column(String(20), nullable=False)
    verification_status = Column(String(30), default="PENDING", nullable=False)
    identity_verification_status = Column(String(30), default="PENDING", nullable=False)
    registration_verification_status = Column(String(30), default="PENDING", nullable=False)
    registration_authority = Column(String(120), nullable=True)
    operational_areas = Column(JSONB, nullable=False, server_default="[]")
    contact_verified_at = Column(DateTime(timezone=True), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verification_remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    volunteers = relationship("Volunteer", back_populates="organization")
    inventories = relationship("Inventory", back_populates="organization")
    vehicles = relationship("Vehicle", back_populates="organization")
    documents = relationship("Document", back_populates="organization")


class OrganizationApplicant(Base):
    """Associate one applicant with the organization submitted for review."""
    __tablename__ = "organization_applicants"
    user_id = Column(BigInteger, ForeignKey("users.id"), primary_key=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=False, unique=True)


# 3. CITIZENS

class Citizen(Base):
    __tablename__ = "citizens"

    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    user_id = Column(BigInteger, ForeignKey("users.id"), nullable=False, unique=True)
    address = Column(Text, nullable=True)
    location = Column(String(200), nullable=False)
    emergency_contact = Column(String(20), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    user = relationship("User", back_populates="citizen_profiles")
    relief_requests = relationship("ReliefRequest", back_populates="citizen")


# 4. VOLUNTEERS

class Volunteer(Base):
    __tablename__ = "volunteers"
    __table_args__ = (
        CheckConstraint("verification_status IN ('PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED')", name="ck_volunteers_verification_status"),
        CheckConstraint("identity_verification_status IN ('PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED')", name="ck_volunteers_identity_status"),
        CheckConstraint("operational_readiness_status IN ('PENDING','READY','NOT_READY','SUSPENDED')", name="ck_volunteers_readiness_status"),
    )

    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    user_id = Column(BigInteger, ForeignKey("users.id"), nullable=False, unique=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=True)
    skills = Column(JSON, nullable=True)
    training_details = Column(Text, nullable=True)
    availability_status = Column(String(30), default="UNAVAILABLE", nullable=False)
    verification_status = Column(String(30), default="PENDING", nullable=False)
    identity_verification_status = Column(String(30), default="PENDING", nullable=False)
    operational_readiness_status = Column(String(30), default="PENDING", nullable=False)
    max_assignment_capacity = Column(Integer, nullable=False, server_default="1")
    certifications = Column(JSONB, nullable=False, server_default="[]")
    operational_areas = Column(JSONB, nullable=False, server_default="[]")
    verified_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verification_remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    user = relationship("User", back_populates="volunteer_profiles", foreign_keys=[user_id])
    organization = relationship("Organization", back_populates="volunteers")
    vehicles = relationship("Vehicle", back_populates="volunteer")
    allocations = relationship("Allocation", back_populates="volunteer")


# 5. DISASTER EVENTS

class DisasterEvent(Base):
    __tablename__ = "disaster_events"


    __table_args__ = (
        CheckConstraint(
            "latitude BETWEEN -90 AND 90",
            name="ck_disaster_events_latitude_range",
        ),
        CheckConstraint(
            "longitude BETWEEN -180 AND 180",
            name="ck_disaster_events_longitude_range",
        ),
        CheckConstraint(
            "(latitude IS NULL AND longitude IS NULL) OR "
            "(latitude IS NOT NULL AND longitude IS NOT NULL)",
            name="ck_disaster_events_gps_pair",
        ),
        CheckConstraint("expected_end_at IS NULL OR expected_end_at >= started_at", name="ck_disaster_events_effective_dates"),
        CheckConstraint(
            "(red_radius_km IS NULL AND yellow_radius_km IS NULL AND green_radius_km IS NULL) OR "
            "(red_radius_km > 0 AND red_radius_km < yellow_radius_km AND "
            "yellow_radius_km < green_radius_km AND green_radius_km <= 500)",
            name="ck_disaster_events_zone_radii",
        ),
        CheckConstraint("status IN ('DRAFT','ACTIVE','RESPONSE','RECOVERY','CLOSED')", name="ck_disaster_events_lifecycle_status"),
    )


    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    event_name = Column(String(150), nullable=False)
    disaster_type = Column(String(50), nullable=False)
    description = Column(Text, nullable=True)
    affected_location = Column(String(200), nullable=False)
    state = Column(String(100), nullable=True)
    district = Column(String(120), nullable=True)
    city = Column(String(120), nullable=True)
    mandal = Column(String(120), nullable=True)
    village = Column(String(120), nullable=True)
    ward = Column(String(120), nullable=True)
    locality = Column(String(160), nullable=True)
    postal_code = Column(String(12), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    severity = Column(String(30), nullable=False)
    status = Column(String(30), default="DRAFT", server_default="DRAFT", nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False)
    expected_end_at = Column(DateTime(timezone=True))
    closed_at = Column(DateTime(timezone=True))
    emergency_instructions = Column(Text)
    supported_relief_categories = Column(JSONB, nullable=False, server_default="[]")
    red_radius_km = Column(Float)
    yellow_radius_km = Column(Float)
    green_radius_km = Column(Float)
    zone_config_version = Column(Integer, nullable=False, server_default="0")
    created_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    activated_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    relief_requests = relationship("ReliefRequest", back_populates="disaster")
    created_by = relationship("User", foreign_keys=[created_by_id])


# 6. SHELTERS

class Shelter(Base):
    __tablename__ = "shelters"

    __table_args__ = (
        CheckConstraint("total_capacity > 0", name="ck_shelters_total_capacity"),
        CheckConstraint("current_occupancy >= 0", name="ck_shelters_current_occupancy"),
        CheckConstraint("current_occupancy + reserved_occupancy <= total_capacity", name="ck_shelter_capacity_accounting"),
        CheckConstraint(
            "latitude BETWEEN -90 AND 90",
            name="ck_shelters_latitude_range",
        ),
        CheckConstraint(
            "longitude BETWEEN -180 AND 180",
            name="ck_shelters_longitude_range",
        ),
        CheckConstraint(
            "(latitude IS NULL AND longitude IS NULL) OR "
            "(latitude IS NOT NULL AND longitude IS NOT NULL)",
            name="ck_shelters_gps_pair",
        ),
        CheckConstraint("operational_status IN ('OPERATIONAL','MAINTENANCE','CLOSED','PENDING_REVIEW')", name="ck_shelter_operational_status"),
    )



    id = Column(BigInteger, Identity(), primary_key=True)
    name = Column(String(150), nullable=False)
    address = Column(Text, nullable=False)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    manager_id = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    total_capacity = Column(Integer, nullable=False)
    current_occupancy = Column(Integer, default=0, nullable=False)
    reserved_occupancy = Column(Integer, default=0, server_default="0", nullable=False)
    facilities = Column(JSON, nullable=True)
    status = Column(String(30), default="ACTIVE", nullable=False)
    operational_status = Column(String(24), nullable=False, server_default="OPERATIONAL")
    operationally_suitable = Column(Boolean, nullable=False, server_default="false")
    accessibility = Column(JSONB, nullable=False, server_default="{}")
    organization_id = Column(BigInteger, ForeignKey("organizations.id", ondelete="SET NULL"))
    created_at = Column(DateTime, server_default=func.now())

    manager = relationship("User", back_populates="managed_shelters")
    allocations = relationship("Allocation", back_populates="shelter")


# 7. RESOURCES

class Resource(Base):
    __tablename__ = "resources"

    id = Column(BigInteger, Identity(), primary_key=True)
    resource_name = Column(String(100), nullable=False)
    category = Column(String(50), nullable=False)
    unit = Column(String(30), nullable=False)
    description = Column(Text, nullable=True)

    inventories = relationship("Inventory", back_populates="resource")


# 8. INVENTORY

class Inventory(Base):
    __tablename__ = "inventory"

    __table_args__ = (
        CheckConstraint("available_quantity >= 0 AND reserved_quantity >= 0 AND dispatched_quantity >= 0 AND distributed_quantity >= 0 AND damaged_quantity >= 0", name="ck_inventory_quantities_nonnegative"),
        CheckConstraint("available_quantity + reserved_quantity + dispatched_quantity + distributed_quantity + damaged_quantity = physical_quantity", name="ck_inventory_quantity_reconciliation"),
    )

    id = Column(BigInteger, Identity(), primary_key=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=False)
    resource_id = Column(BigInteger, ForeignKey("resources.id"), nullable=False)
    available_quantity = Column(Integer, default=0, nullable=False)
    reserved_quantity = Column(Integer, default=0, nullable=False)
    physical_quantity = Column(Integer, nullable=False, server_default="0",
        default=lambda context: (context.get_current_parameters().get("available_quantity") or 0) +
            (context.get_current_parameters().get("reserved_quantity") or 0))
    dispatched_quantity = Column(Integer, nullable=False, server_default="0")
    distributed_quantity = Column(Integer, nullable=False, server_default="0")
    damaged_quantity = Column(Integer, nullable=False, server_default="0")
    storage_location = Column(String(240), nullable=False, server_default="Unspecified")
    expires_at = Column(DateTime(timezone=True))
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    organization = relationship("Organization", back_populates="inventories")
    resource = relationship("Resource", back_populates="inventories")


# 9. VEHICLES

class Vehicle(Base):
    __tablename__ = "vehicles"

    __table_args__ = (
        CheckConstraint("seating_capacity > 0", name="ck_vehicle_seating_capacity"),
        CheckConstraint("cargo_capacity_kg IS NULL OR cargo_capacity_kg >= 0", name="ck_vehicle_cargo_capacity"),
        CheckConstraint("(latitude IS NULL AND longitude IS NULL) OR (latitude IS NOT NULL AND longitude IS NOT NULL)", name="ck_vehicle_gps_pair"),
        CheckConstraint("latitude IS NULL OR latitude BETWEEN -90 AND 90", name="ck_vehicle_latitude"),
        CheckConstraint("longitude IS NULL OR longitude BETWEEN -180 AND 180", name="ck_vehicle_longitude"),
    )

    id = Column(BigInteger, Identity(), primary_key=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=True)
    volunteer_id = Column(BigInteger, ForeignKey("volunteers.id"), nullable=True)
    vehicle_type = Column(String(50), nullable=False)
    registration_number = Column(String(30), unique=True, nullable=True)
    seating_capacity = Column(Integer, nullable=False)
    availability_status = Column(String(30), default="AVAILABLE", nullable=False)
    cargo_capacity_kg = Column(Float)
    latitude = Column(Float)
    longitude = Column(Float)
    operational_areas = Column(JSONB, nullable=False, server_default="[]")
    operational_status = Column(String(24), nullable=False, server_default="PENDING_VERIFICATION")
    verification_status = Column(String(24), nullable=False, server_default="PENDING")
    verified_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    verified_at = Column(DateTime(timezone=True))
    is_ambulance = Column(Boolean, nullable=False, server_default="false")
    ambulance_verified = Column(Boolean, nullable=False, server_default="false")

    organization = relationship("Organization", back_populates="vehicles")
    volunteer = relationship("Volunteer", back_populates="vehicles")


# 10. RELIEF REQUESTS

class ReliefRequest(Base):
    __tablename__ = "relief_requests"

    
    __table_args__ = (
        CheckConstraint("people_count > 0"),
        CheckConstraint(
            "latitude BETWEEN -90 AND 90",
            name="ck_relief_requests_latitude_range",
        ),
        CheckConstraint(
            "longitude BETWEEN -180 AND 180",
            name="ck_relief_requests_longitude_range",
        ),
        CheckConstraint(
            "(latitude IS NULL AND longitude IS NULL) OR "
            "(latitude IS NOT NULL AND longitude IS NOT NULL)",
            name="ck_relief_requests_gps_pair",
        ),
        CheckConstraint("status IN ('SUBMITTED','PENDING','UNDER_REVIEW','PENDING_ANALYSIS','MANUAL_REVIEW','AWAITING_APPROVAL','APPROVED','ALLOCATED','DISPATCHED','IN_PROGRESS','PARTIALLY_FULFILLED','DELIVERED','COMPLETED','CANCELLED','REJECTED')", name="ck_relief_request_status_domain"),
        UniqueConstraint("citizen_id", "idempotency_key", name="uq_relief_request_citizen_idempotency"),
    )


    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    citizen_id = Column(BigInteger, ForeignKey("citizens.id"), nullable=False)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id"), nullable=False)
    description = Column(Text, nullable=False)
    original_description = Column(Text, nullable=True)
    contact_phone = Column(String(20), nullable=True)
    location = Column(String(200), nullable=False)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    location_accuracy_m = Column(Float)
    location_source = Column(String(24), nullable=False, server_default="MANUAL_ADDRESS")
    location_confirmed = Column(Boolean, nullable=False, server_default="false")
    location_captured_at = Column(DateTime(timezone=True))
    state = Column(String(100))
    district = Column(String(120))
    city = Column(String(120))
    mandal = Column(String(120))
    village = Column(String(120))
    ward = Column(String(120))
    colony = Column(String(160))
    locality = Column(String(160))
    postal_code = Column(String(12))
    location_zone = Column(String(12), nullable=False, server_default="UNKNOWN")
    location_distance_km = Column(Float)
    location_config_version = Column(Integer)
    location_classified_at = Column(DateTime(timezone=True))
    location_uncertain = Column(Boolean, nullable=False, server_default="true")
    submitted_location_zone = Column(String(12), nullable=False, server_default="UNKNOWN")
    submitted_location_distance_km = Column(Float)
    submitted_location_config_version = Column(Integer)
    submitted_location_classified_at = Column(DateTime(timezone=True))
    people_count = Column(Integer, nullable=False)
    assistance_type = Column(JSON, nullable=False)
    adults_count = Column(Integer, nullable=True)
    children_count = Column(Integer, nullable=True)
    vulnerable_people = Column(JSONB, nullable=False, server_default="[]")
    resource_requirements = Column(JSONB, nullable=False, server_default="{}")
    urgent_requirements = Column(JSONB, nullable=False, server_default="[]")
    preferred_language = Column(String(12), nullable=False, server_default="en")
    idempotency_key = Column(String(128), nullable=True)
    idempotency_payload_digest = Column(String(64), nullable=True)
    priority = Column(String(30), default="MEDIUM", nullable=False)
    priority_reasons = Column(JSONB, nullable=False, server_default="[]")
    priority_overridden_by = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    priority_override_reason = Column(Text)
    status = Column(String(30), default="SUBMITTED", nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    citizen = relationship("Citizen", back_populates="relief_requests")
    disaster = relationship("DisasterEvent", back_populates="relief_requests")
    allocations = relationship("Allocation", back_populates="request")
    approval_requests = relationship("ApprovalRequest", back_populates="request")


# 11. ALLOCATIONS

class Allocation(Base):
    __tablename__ = "allocations"
    __table_args__ = (Index("uq_allocations_approval_request", "approval_request_id", unique=True, postgresql_where=text("approval_request_id IS NOT NULL")),)

    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id"), nullable=False)
    approval_request_id = Column(BigInteger, ForeignKey("approval_requests.id", ondelete="RESTRICT"), nullable=True, index=True)
    shelter_id = Column(BigInteger, ForeignKey("shelters.id"), nullable=True)
    volunteer_id = Column(BigInteger, ForeignKey("volunteers.id"), nullable=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=True)
    approved_by = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    allocation_details = Column(JSON, nullable=False)
    status = Column(String(30), default="APPROVED", nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    request = relationship("ReliefRequest", back_populates="allocations")
    shelter = relationship("Shelter", back_populates="allocations")
    volunteer = relationship("Volunteer", back_populates="allocations")
    approver = relationship("User", back_populates="approved_allocations")


# 12. APPROVAL REQUESTS

class ApprovalRequest(Base):
    __tablename__ = "approval_requests"
    __table_args__ = (
        Index("uq_approval_requests_workflow", "workflow_id", unique=True),
        Index("uq_approval_requests_active_request_type", "request_id", "approval_type", unique=True,
              postgresql_where=text("decision IN ('PENDING','APPROVED')")),
    )

    id = Column(BigInteger, Identity(), primary_key=True)
    workflow_id = Column(String(100), nullable=False)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id"), nullable=False)
    approval_type = Column(String(50), nullable=False)
    proposed_plan = Column(JSON, nullable=False)
    approved_by = Column(BigInteger, ForeignKey("users.id"), nullable=True)
    decision = Column(String(30), default="PENDING", nullable=False)
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    decided_at = Column(DateTime, nullable=True)

    request = relationship("ReliefRequest", back_populates="approval_requests")
    approver = relationship("User", back_populates="approval_decisions")


# 13. DOCUMENTS

class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (CheckConstraint("document_status IN ('UPLOADED','PROCESSING','READY','FAILED','ARCHIVED')", name="ck_documents_status"),)

    id = Column(BigInteger, Identity(), primary_key=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=True)
    document_name = Column(String(200), nullable=False)
    file_path = Column(Text, nullable=False)
    document_type = Column(String(50), nullable=False)
    access_level = Column(String(30), nullable=False)
    uploaded_by = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    sha256 = Column(String(64), index=True)
    issuing_authority = Column(String(200))
    description = Column(Text)
    source_url = Column(Text)
    publication_date = Column(DateTime(timezone=True))
    effective_date = Column(DateTime(timezone=True))
    expiry_date = Column(DateTime(timezone=True))
    language = Column(String(12), nullable=False, server_default="en")
    applicability = Column(JSONB, nullable=False, server_default="{}")
    authorized_roles = Column(JSONB, nullable=False, server_default='["CITIZEN","VOLUNTEER","NGO","ADMIN"]')
    document_status = Column(String(20), nullable=False, server_default="UPLOADED")
    active_version_id = Column(BigInteger, ForeignKey("document_versions.id", use_alter=True, name="fk_documents_active_version_id_document_versions"))
    archived_at = Column(DateTime(timezone=True))

    organization = relationship("Organization", back_populates="documents")
    uploader = relationship("User", back_populates="uploaded_documents")
    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")
    versions = relationship("DocumentVersion", back_populates="document", foreign_keys="DocumentVersion.document_id", cascade="all, delete-orphan")
    active_version = relationship("DocumentVersion", foreign_keys=[active_version_id], post_update=True)


# 14. DOCUMENT CHUNKS

class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (UniqueConstraint("document_version_id", "chunk_index", name="uq_document_chunks_version_index"),)

    id = Column(BigInteger, Identity(), primary_key=True)
    document_id = Column(BigInteger, ForeignKey("documents.id"), nullable=False)
    organization_id = Column(BigInteger, nullable=True)
    chunk_content = Column(Text, nullable=False)
    embedding = Column(Vector(2048), nullable=False)
    page_number = Column(Integer, nullable=True)
    chunk_metadata = Column("metadata", JSONB, nullable=True)
    document_version_id = Column(BigInteger, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=True, index=True)
    chunk_index = Column(Integer, nullable=False, server_default="0")
    section_heading = Column(String(500))

    document = relationship("Document", back_populates="chunks")
    document_version = relationship("DocumentVersion", back_populates="chunks")


class DocumentEmbeddingSet(Base):
    """A complete, version-scoped vector space for one embedding provider/model."""
    __tablename__ = "document_embedding_sets"
    __table_args__ = (
        UniqueConstraint(
            "document_version_id", "provider", "model", "dimensions",
            name="uq_document_embedding_set_space",
        ),
        CheckConstraint("provider IN ('NVIDIA','GEMINI')", name="ck_document_embedding_set_provider"),
        CheckConstraint("dimensions = 2048", name="ck_document_embedding_set_dimensions"),
        CheckConstraint("status IN ('PROCESSING','FAILED','READY')", name="ck_document_embedding_set_status"),
        CheckConstraint("expected_chunks >= 0 AND embedded_chunks >= 0", name="ck_document_embedding_set_counts"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    document_version_id = Column(BigInteger, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(20), nullable=False)
    model = Column(String(200), nullable=False)
    dimensions = Column(Integer, nullable=False, server_default="2048")
    status = Column(String(20), nullable=False, server_default="PROCESSING")
    expected_chunks = Column(Integer, nullable=False, server_default="0")
    embedded_chunks = Column(Integer, nullable=False, server_default="0")
    failure_category = Column(String(48))
    is_legacy_backfill = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    document_version = relationship("DocumentVersion")
    vectors = relationship("DocumentChunkEmbedding", back_populates="embedding_set", cascade="all, delete-orphan")


class DocumentChunkEmbedding(Base):
    """Provider-specific vector; the legacy chunk vector remains untouched."""
    __tablename__ = "document_chunk_embeddings"
    __table_args__ = (
        UniqueConstraint("embedding_set_id", "document_chunk_id", name="uq_document_chunk_embedding_set_chunk"),
        CheckConstraint("dimensions = 2048", name="ck_document_chunk_embedding_dimensions"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    embedding_set_id = Column(BigInteger, ForeignKey("document_embedding_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    document_chunk_id = Column(BigInteger, ForeignKey("document_chunks.id", ondelete="CASCADE"), nullable=False, index=True)
    dimensions = Column(Integer, nullable=False, server_default="2048")
    embedding = Column(Vector(2048), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

    embedding_set = relationship("DocumentEmbeddingSet", back_populates="vectors")
    document_chunk = relationship("DocumentChunk")


class EmbeddingProviderSetting(Base):
    """Single administrator-selected provider profile for ingestion and RAG."""
    __tablename__ = "embedding_provider_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_embedding_provider_settings_singleton"),
        CheckConstraint("provider IN ('NVIDIA','GEMINI')", name="ck_embedding_provider_settings_provider"),
        CheckConstraint("dimensions = 2048", name="ck_embedding_provider_settings_dimensions"),
    )
    id = Column(Integer, primary_key=True, server_default="1")
    provider = Column(String(20), nullable=False)
    model = Column(String(200), nullable=False)
    dimensions = Column(Integer, nullable=False, server_default="2048")
    updated_by = Column(BigInteger, ForeignKey("users.id"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())




# 15. AGENT RUNS

class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (Index("uq_agent_runs_supervisor_running_request", "request_id", unique=True,
                            postgresql_where=text("agent_name = 'SUPERVISOR' AND execution_status = 'RUNNING' AND request_id IS NOT NULL")),)

    id = Column(BigInteger, Identity(), primary_key=True)
    workflow_id = Column(String(100), nullable=False)
    agent_name = Column(String(100), nullable=False)
    request_id = Column(BigInteger, nullable=True)
    execution_status = Column(String(30), nullable=False)
    input_data = Column(JSON, nullable=True)
    output_data = Column(JSON, nullable=True)
    started_at = Column(DateTime, server_default=func.now())
    completed_at = Column(DateTime, nullable=True)


# 16. AUDIT LOGS

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(BigInteger, Identity(), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    action = Column(String(100), nullable=False)
    entity_type = Column(String(100), nullable=False)
    entity_id = Column(BigInteger, nullable=True)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    user = relationship("User", back_populates="audit_logs")


# 17. NOTIFICATIONS

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(
        BigInteger,
        primary_key=True,
        index=True,
    )

    user_id = Column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    request_id = Column(
        BigInteger,
        ForeignKey("relief_requests.id"),
        nullable=True,
        index=True,
    )

    event_key = Column(
        String(200),
        unique=True,
        nullable=False,
    )

    notification_type = Column(
        String(50),
        nullable=False,
    )

    title = Column(
        String(200),
        nullable=False,
    )

    message = Column(
        Text,
        nullable=False,
    )

    is_read = Column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )

    email_status = Column(
        String(20),
        default="NOT_REQUIRED",
        server_default="NOT_REQUIRED",
        nullable=False,
    )

    created_at = Column(
        DateTime,
        server_default=func.now(),
        nullable=False,
    )

    sent_at = Column(
        DateTime,
        nullable=True,
    )

    user = relationship("User")
    relief_request = relationship("ReliefRequest")


# V2 operational foundations. LangGraph checkpoint tables remain owned by
# LangGraph's PostgreSQL saver, not by application ORM metadata.
class AdminInitialization(Base):
    __tablename__ = "admin_initialization"
    id = Column(BigInteger, Identity(), primary_key=True)
    token_hash = Column(String(255), nullable=False, unique=True)
    consumed_at = Column(DateTime(timezone=True))
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class IdentityVerification(Base):
    __tablename__ = "identity_verifications"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','UNDER_REVIEW','ON_HOLD','VERIFIED','REJECTED','SUSPENDED','FAILED')", name="ck_identity_verifications_status"),
        CheckConstraint("identity_type IN ('AADHAAR','VOTER_ID','DRIVING_LICENCE','ALTERNATIVE')", name="ck_identity_verifications_type"),
        CheckConstraint("method IN ('MOCK','PROVIDER_HOSTED','MANUAL')", name="ck_identity_verifications_method"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    provider = Column(String(50), nullable=False)
    identity_type = Column(String(32), nullable=False)
    method = Column(String(24), nullable=False)
    purpose = Column(String(200), nullable=False)
    consent_version = Column(String(40), nullable=False, server_default="resqnet-identity-v1")
    consented_at = Column(DateTime(timezone=True), nullable=False)
    provider_reference = Column(String(200), unique=True)
    provider_subject_digest = Column(String(128), index=True)
    potential_duplicate = Column(Boolean, nullable=False, server_default="false")
    duplicate_of_id = Column(BigInteger, ForeignKey("identity_verifications.id", ondelete="SET NULL"))
    status = Column(String(20), nullable=False, server_default="PENDING")
    masked_identifier = Column(String(32))
    is_mock = Column(Boolean, nullable=False, server_default="false")
    identifier_digest = Column(String(128), unique=True)
    result_metadata = Column(JSONB, nullable=False, server_default="{}")
    submitted_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    under_review_at = Column(DateTime(timezone=True))
    reviewed_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    administrator_remarks = Column(Text)
    retention_until = Column(DateTime(timezone=True))
    retention_purged_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    verified_at = Column(DateTime(timezone=True))


class IdentityVerificationEvent(Base):
    """Append-only status and review history; remarks must exclude identity data."""
    __tablename__ = "identity_verification_events"
    id = Column(BigInteger, Identity(), primary_key=True)
    verification_id = Column(BigInteger, ForeignKey("identity_verifications.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    from_status = Column(String(20))
    to_status = Column(String(20), nullable=False)
    action = Column(String(40), nullable=False)
    remarks = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ProfileVerificationEvent(Base):
    """Review trail for volunteer and NGO profile approval transitions."""
    __tablename__ = "profile_verification_events"
    __table_args__ = (
        CheckConstraint("profile_type IN ('VOLUNTEER','NGO')", name="ck_profile_verification_event_type"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    profile_type = Column(String(20), nullable=False)
    profile_id = Column(BigInteger, nullable=False, index=True)
    actor_user_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    from_status = Column(String(20))
    to_status = Column(String(20), nullable=False)
    remarks = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class IdentityWebhookEvent(Base):
    """Idempotency ledger stores digests only, never raw provider payloads."""
    __tablename__ = "identity_webhook_events"
    id = Column(BigInteger, Identity(), primary_key=True)
    provider = Column(String(50), nullable=False)
    event_id_digest = Column(String(64), nullable=False, unique=True)
    payload_digest = Column(String(64), nullable=False)
    processed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class IdentityCardToken(Base):
    __tablename__ = "identity_card_tokens"
    id = Column(BigInteger, Identity(), primary_key=True)
    jti_digest = Column(String(64), nullable=False, unique=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id = Column(BigInteger, Identity(), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_digest = Column(String(128), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
    revoked_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PasswordRecoveryToken(Base):
    __tablename__ = "password_recovery_tokens"
    id = Column(BigInteger, Identity(), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_digest = Column(String(128), nullable=False, unique=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OTPChallenge(Base):
    __tablename__ = "otp_challenges"
    id = Column(BigInteger, Identity(), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    purpose = Column(String(40), nullable=False)
    secret_digest = Column(String(128), nullable=False)
    phone_digest = Column(String(128), nullable=False, server_default="")
    attempts = Column(Integer, nullable=False, server_default="0")
    max_attempts = Column(Integer, nullable=False, server_default="5")
    resend_after = Column(DateTime(timezone=True), nullable=False)
    delivery_mode = Column(String(20), nullable=False, server_default="MOCK")
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AdminMFACredential(Base):
    """Encrypted TOTP secret and one-use recovery-code digests for an admin."""
    __tablename__ = "admin_mfa_credentials"
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    secret_ciphertext = Column(Text, nullable=False)
    confirmed_at = Column(DateTime(timezone=True))
    last_totp_step = Column(BigInteger)
    recovery_code_digests = Column(JSONB, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AuthRateLimit(Base):
    """Shared PostgreSQL fixed-window counters for authentication endpoints."""
    __tablename__ = "auth_rate_limits"
    bucket_hash = Column(String(64), primary_key=True)
    attempts = Column(Integer, nullable=False, server_default="0")
    window_started_at = Column(DateTime(timezone=True), nullable=False)
    blocked_until = Column(DateTime(timezone=True))
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    __table_args__ = (Index("ix_auth_rate_limits_updated_at", "updated_at"),)


class AffectedArea(Base):
    __tablename__ = "affected_areas"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="ck_affected_areas_status"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    severity = Column(String(30), nullable=False)
    geometry = Column(JSONB)
    state = Column(String(100))
    district = Column(String(120))
    city = Column(String(120))
    mandal = Column(String(120))
    village = Column(String(120))
    ward = Column(String(120))
    locality = Column(String(160))
    postal_code = Column(String(12))
    status = Column(String(16), nullable=False, server_default="ACTIVE")
    created_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class EmergencyReport(Base):
    __tablename__ = "emergency_reports"
    __table_args__ = (
        CheckConstraint("latitude IS NULL OR latitude BETWEEN -90 AND 90", name="ck_emergency_reports_latitude_range"),
        CheckConstraint("longitude IS NULL OR longitude BETWEEN -180 AND 180", name="ck_emergency_reports_longitude_range"),
        CheckConstraint("(latitude IS NULL AND longitude IS NULL) OR (latitude IS NOT NULL AND longitude IS NOT NULL)", name="ck_emergency_reports_gps_pair"),
        CheckConstraint("location_zone IN ('RED','YELLOW','GREEN','OUTSIDE','UNKNOWN')", name="ck_emergency_reports_zone"),
        CheckConstraint("status IN ('RECEIVED','UNDER_REVIEW','REFERRED','RESOLVED','CLOSED')", name="ck_emergency_reports_status"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id", ondelete="SET NULL"), nullable=True, index=True)
    reporter_user_id = Column(BigInteger, ForeignKey("users.id"), index=True)
    report_type = Column(String(50), nullable=False)
    description = Column(Text, nullable=False)
    status = Column(String(30), nullable=False, server_default="RECEIVED")
    location = Column(String(300), nullable=False)
    latitude = Column(Float)
    longitude = Column(Float)
    location_accuracy_m = Column(Float)
    location_source = Column(String(24), nullable=False, server_default="MANUAL_ADDRESS")
    location_confirmed = Column(Boolean, nullable=False, server_default="false")
    location_captured_at = Column(DateTime(timezone=True))
    state = Column(String(100))
    district = Column(String(120))
    city = Column(String(120))
    mandal = Column(String(120))
    village = Column(String(120))
    ward = Column(String(120))
    colony = Column(String(160))
    locality = Column(String(160))
    postal_code = Column(String(12))
    location_zone = Column(String(12), nullable=False, server_default="UNKNOWN")
    location_distance_km = Column(Float)
    location_config_version = Column(Integer)
    location_classified_at = Column(DateTime(timezone=True))
    location_uncertain = Column(Boolean, nullable=False, server_default="true")
    eligibility_outcome = Column(String(32), nullable=False, server_default="LOCATION_UNCONFIRMED")
    reviewed_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DisasterZoneConfiguration(Base):
    """Append-only snapshot of operational zone configuration versions."""
    __tablename__ = "disaster_zone_configurations"
    __table_args__ = (
        UniqueConstraint("disaster_id", "version", name="uq_disaster_zone_config_version"),
        CheckConstraint("(latitude IS NULL AND longitude IS NULL) OR (latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)", name="ck_disaster_zone_config_coordinates_pair"),
        CheckConstraint("(red_radius_km IS NULL AND yellow_radius_km IS NULL AND green_radius_km IS NULL) OR (red_radius_km > 0 AND red_radius_km < yellow_radius_km AND yellow_radius_km < green_radius_km AND green_radius_km <= 500)", name="ck_disaster_zone_config_radii_order"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    latitude = Column(Float)
    longitude = Column(Float)
    red_radius_km = Column(Float)
    yellow_radius_km = Column(Float)
    green_radius_km = Column(Float)
    effective_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    reason = Column(String(500), nullable=False)
    affected_areas_snapshot = Column(JSONB, nullable=False, server_default="[]")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DisasterLifecycleEvent(Base):
    __tablename__ = "disaster_lifecycle_events"
    id = Column(BigInteger, Identity(), primary_key=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id", ondelete="CASCADE"), nullable=False, index=True)
    from_status = Column(String(20))
    to_status = Column(String(20), nullable=False)
    actor_user_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    reason = Column(String(500))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class LocationClassificationHistory(Base):
    """Privacy-minimized historical classification (does not duplicate GPS)."""
    __tablename__ = "location_classification_history"
    __table_args__ = (
        CheckConstraint("zone IN ('RED','YELLOW','GREEN','OUTSIDE','UNKNOWN')", name="ck_location_history_zone"),
        CheckConstraint("(request_id IS NULL) <> (emergency_report_id IS NULL)", name="ck_location_history_subject"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id", ondelete="CASCADE"), nullable=False, index=True)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id", ondelete="CASCADE"), index=True)
    emergency_report_id = Column(BigInteger, ForeignKey("emergency_reports.id", ondelete="CASCADE"), index=True)
    zone = Column(String(12), nullable=False)
    distance_km = Column(Float)
    accuracy_m = Column(Float)
    uncertain = Column(Boolean, nullable=False)
    config_version = Column(Integer, nullable=False)
    location_source = Column(String(24), nullable=False)
    classified_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ReliefRequestStatusHistory(Base):
    __tablename__ = "relief_request_status_history"
    id = Column(BigInteger, Identity(), primary_key=True)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    prior_status = Column(String(30))
    new_status = Column(String(30), nullable=False)
    changed_by = Column(BigInteger, ForeignKey("users.id"))
    note = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FraudReview(Base):
    __tablename__ = "fraud_reviews"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_fraud_review_request"),
        CheckConstraint("status IN ('PENDING','CLEARED','CONFIRMED','INVESTIGATE')", name="ck_fraud_review_status_domain"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(30), nullable=False, server_default="PENDING")
    risk_score = Column(Float)
    reason_codes = Column(JSONB, nullable=False, server_default="[]")
    reviewed_by = Column(BigInteger, ForeignKey("users.id"))
    reviewed_at = Column(DateTime(timezone=True))
    reviewer_remarks = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ResourceReservation(Base):
    __tablename__ = "resource_reservations"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_resource_reservation_quantity"),
        CheckConstraint("dispatched_quantity >= 0 AND distributed_quantity >= 0 AND returned_quantity >= 0 AND dispatched_quantity <= quantity AND distributed_quantity <= dispatched_quantity AND returned_quantity <= dispatched_quantity - distributed_quantity", name="ck_resource_reservation_lifecycle_quantities"),
        CheckConstraint("status IN ('HELD','RESERVED','DISPATCHED','PARTIALLY_DISTRIBUTED','DISTRIBUTED','RELEASED','RETURNED','CANCELLED')", name="ck_resource_reservation_status"),
        UniqueConstraint("allocation_id", "inventory_id", name="uq_reservation_allocation_inventory"),
        UniqueConstraint("idempotency_key", name="uq_reservation_idempotency"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    inventory_id = Column(BigInteger, ForeignKey("inventory.id"), nullable=False, index=True)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id"), nullable=False, index=True)
    allocation_id = Column(BigInteger, ForeignKey("allocations.id", ondelete="CASCADE"), nullable=True, index=True)
    allocation_item_id = Column(BigInteger, ForeignKey("allocation_items.id", ondelete="SET NULL"), nullable=True)
    quantity = Column(Integer, nullable=False)
    dispatched_quantity = Column(Integer, nullable=False, server_default="0")
    distributed_quantity = Column(Integer, nullable=False, server_default="0")
    returned_quantity = Column(Integer, nullable=False, server_default="0")
    status = Column(String(30), nullable=False, server_default="RESERVED")
    idempotency_key = Column(String(128))
    expires_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DisasterSupportOffer(Base):
    __tablename__ = "disaster_support_offers"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_support_offer_quantity"),
        CheckConstraint("status IN ('OFFERED','ACTIVE','WITHDRAWN','EXHAUSTED','SUSPENDED','ACCEPTED','FULFILLED','CANCELLED')", name="ck_support_offer_status"),
        CheckConstraint("available_until IS NULL OR available_from IS NULL OR available_until > available_from", name="ck_support_offer_time_window"),
        CheckConstraint("offer_type IN ('INVENTORY','VEHICLE','SHELTER','VOLUNTEERS')", name="ck_support_offer_type"),
        CheckConstraint("status IN ('SUSPENDED','WITHDRAWN','EXHAUSTED','FULFILLED','CANCELLED') OR (offer_type = 'INVENTORY' AND inventory_id IS NOT NULL AND resource_id IS NOT NULL AND vehicle_id IS NULL AND shelter_id IS NULL AND volunteer_capacity = 0) OR (offer_type = 'VEHICLE' AND inventory_id IS NULL AND resource_id IS NULL AND vehicle_id IS NOT NULL AND shelter_id IS NULL AND volunteer_capacity = 0) OR (offer_type = 'SHELTER' AND inventory_id IS NULL AND resource_id IS NULL AND vehicle_id IS NULL AND shelter_id IS NOT NULL AND volunteer_capacity = 0) OR (offer_type = 'VOLUNTEERS' AND inventory_id IS NULL AND resource_id IS NULL AND vehicle_id IS NULL AND shelter_id IS NULL AND volunteer_capacity > 0)", name="ck_support_offer_single_target"),
        UniqueConstraint("organization_id", "disaster_id", "inventory_id", name="uq_support_offer_org_disaster_inventory"),
        UniqueConstraint("organization_id", "disaster_id", "vehicle_id", name="uq_support_offer_org_disaster_vehicle"),
        UniqueConstraint("organization_id", "disaster_id", "shelter_id", name="uq_support_offer_org_disaster_shelter"),
        UniqueConstraint("organization_id", "idempotency_key", name="uq_support_offer_idempotency"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=False, index=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id"), nullable=False, index=True)
    resource_id = Column(BigInteger, ForeignKey("resources.id"), nullable=True)
    inventory_id = Column(BigInteger, ForeignKey("inventory.id", ondelete="RESTRICT"), nullable=True, index=True)
    offer_type = Column(String(20), nullable=False, server_default="INVENTORY")
    vehicle_id = Column(BigInteger, ForeignKey("vehicles.id", ondelete="RESTRICT"), nullable=True)
    shelter_id = Column(BigInteger, ForeignKey("shelters.id", ondelete="RESTRICT"), nullable=True)
    volunteer_capacity = Column(Integer, nullable=False, server_default="0")
    quantity = Column(Integer, nullable=False)
    unit = Column(String(30), nullable=False, server_default="unit")
    operational_area = Column(JSONB, nullable=False, server_default="{}")
    available_from = Column(DateTime(timezone=True))
    available_until = Column(DateTime(timezone=True))
    idempotency_key = Column(String(128))
    status = Column(String(24), nullable=False, server_default="OFFERED")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AllocationItem(Base):
    __tablename__ = "allocation_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_allocation_item_quantity"),
        CheckConstraint("dispatched_quantity >= 0 AND delivered_quantity >= 0 AND returned_quantity >= 0 AND dispatched_quantity <= quantity AND delivered_quantity + returned_quantity <= dispatched_quantity", name="ck_allocation_item_lifecycle_quantities"),
        UniqueConstraint("allocation_id", "inventory_id", name="uq_allocation_item_inventory"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    allocation_id = Column(BigInteger, ForeignKey("allocations.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_id = Column(BigInteger, ForeignKey("resources.id"), nullable=False)
    inventory_id = Column(BigInteger, ForeignKey("inventory.id", ondelete="RESTRICT"), nullable=True, index=True)
    quantity = Column(Integer, nullable=False)
    dispatched_quantity = Column(Integer, nullable=False, server_default="0")
    delivered_quantity = Column(Integer, nullable=False, server_default="0")
    returned_quantity = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (
        CheckConstraint("volunteer_id IS NULL OR organization_id IS NULL", name="ck_assignment_single_responder"),
        CheckConstraint("status IN ('ASSIGNED','ACCEPTED','DECLINED','IN_PROGRESS','PARTIALLY_COMPLETED','COMPLETED','CANCELLED')", name="ck_assignment_status"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    public_reference_id = Column(String(24), unique=True, nullable=False, index=True)
    allocation_id = Column(BigInteger, ForeignKey("allocations.id"), nullable=False, index=True)
    volunteer_id = Column(BigInteger, ForeignKey("volunteers.id"), nullable=True, index=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"), nullable=True, index=True)
    status = Column(String(30), nullable=False, server_default="ASSIGNED")
    accepted_at = Column(DateTime(timezone=True))
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    status_reason = Column(Text)
    operational_instructions = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DeliveryConfirmation(Base):
    __tablename__ = "delivery_confirmations"
    id = Column(BigInteger, Identity(), primary_key=True)
    allocation_item_id = Column(BigInteger, ForeignKey("allocation_items.id"), nullable=False, index=True)
    assignment_id = Column(BigInteger, ForeignKey("assignments.id", ondelete="CASCADE"), nullable=True, index=True)
    confirmed_by = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    quantity_delivered = Column(Integer, nullable=False)
    proof_metadata = Column(JSONB)
    idempotency_key = Column(String(128), nullable=False)
    verification_method = Column(String(24), nullable=False, server_default="OTP")
    manual_reason = Column(Text)
    __table_args__ = (
        CheckConstraint("quantity_delivered > 0", name="ck_delivery_confirmation_quantity"),
        CheckConstraint("verification_method IN ('OTP','ADMIN_MANUAL')", name="ck_delivery_verification_method"),
        UniqueConstraint("confirmed_by", "idempotency_key", name="uq_delivery_confirmation_idempotency"),
    )
    confirmed_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class VolunteerDisasterAvailability(Base):
    __tablename__ = "volunteer_disaster_availability"
    __table_args__ = (
        UniqueConstraint("volunteer_id", "disaster_id", name="uq_volunteer_disaster_availability"),
        CheckConstraint("capacity > 0", name="ck_volunteer_availability_capacity"),
        CheckConstraint("available_until IS NULL OR available_from IS NULL OR available_until > available_from", name="ck_volunteer_availability_window"),
        CheckConstraint("status IN ('AVAILABLE','UNAVAILABLE','SUSPENDED','WITHDRAWN')", name="ck_volunteer_availability_status"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    volunteer_id = Column(BigInteger, ForeignKey("volunteers.id", ondelete="CASCADE"), nullable=False, index=True)
    disaster_id = Column(BigInteger, ForeignKey("disaster_events.id", ondelete="CASCADE"), nullable=False, index=True)
    operational_area = Column(JSONB, nullable=False, server_default="{}")
    available_from = Column(DateTime(timezone=True))
    available_until = Column(DateTime(timezone=True))
    skills = Column(JSONB, nullable=False, server_default="[]")
    capacity = Column(Integer, nullable=False, server_default="1")
    confirmed_latitude = Column(Float)
    confirmed_longitude = Column(Float)
    status = Column(String(20), nullable=False, server_default="AVAILABLE")
    declared_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class VolunteerAffiliation(Base):
    __tablename__ = "volunteer_affiliations"
    __table_args__ = (
        UniqueConstraint("volunteer_id", "organization_id", "effective_from", name="uq_volunteer_affiliation_history"),
        CheckConstraint("status IN ('CONSENTED','APPROVED','REJECTED','ENDED')", name="ck_volunteer_affiliation_status"),
        CheckConstraint("effective_until IS NULL OR effective_until >= effective_from", name="ck_volunteer_affiliation_dates"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    volunteer_id = Column(BigInteger, ForeignKey("volunteers.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(20), nullable=False, server_default="CONSENTED")
    consented_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    approved_by_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    approved_at = Column(DateTime(timezone=True))
    effective_from = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    effective_until = Column(DateTime(timezone=True))
    ended_reason = Column(String(500))


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_inventory_movement_quantity"),
        CheckConstraint("movement_type IN ('RECEIPT','ADJUSTMENT_IN','ADJUSTMENT_OUT','RESERVED','RELEASED','DISPATCHED','DISTRIBUTED','RETURNED','DAMAGED')", name="ck_inventory_movement_type"),
        UniqueConstraint("organization_id", "idempotency_key", name="uq_inventory_movement_idempotency"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    inventory_id = Column(BigInteger, ForeignKey("inventory.id", ondelete="RESTRICT"), nullable=False, index=True)
    organization_id = Column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True)
    actor_user_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    movement_type = Column(String(24), nullable=False)
    quantity = Column(Integer, nullable=False)
    reason = Column(Text, nullable=False)
    idempotency_key = Column(String(128), nullable=False)
    allocation_id = Column(BigInteger, ForeignKey("allocations.id", ondelete="SET NULL"))
    reservation_id = Column(BigInteger, ForeignKey("resource_reservations.id", ondelete="SET NULL"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssignmentProgress(Base):
    __tablename__ = "assignment_progress"
    __table_args__ = (CheckConstraint("progress_type IN ('STARTED','UPDATE','BLOCKED','COMPLETION_EVIDENCE')", name="ck_assignment_progress_type"),)
    id = Column(BigInteger, Identity(), primary_key=True)
    assignment_id = Column(BigInteger, ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    progress_type = Column(String(24), nullable=False)
    note = Column(Text)
    details = Column(JSONB, nullable=False, server_default="{}")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DeliveryOTPChallenge(Base):
    __tablename__ = "delivery_otp_challenges"
    __table_args__ = (
        CheckConstraint("attempts >= 0 AND attempts < 6", name="ck_delivery_otp_attempts"),
        CheckConstraint("status IN ('PENDING','VERIFIED','EXPIRED','LOCKED','REVOKED')", name="ck_delivery_otp_status"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    assignment_id = Column(BigInteger, ForeignKey("assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    recipient_user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_digest = Column(String(64), nullable=False)
    attempts = Column(Integer, nullable=False, server_default="0")
    status = Column(String(16), nullable=False, server_default="PENDING")
    expires_at = Column(DateTime(timezone=True), nullable=False)
    consumed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DocumentVersion(Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_number"),
        UniqueConstraint("file_hash", name="uq_document_versions_file_hash"),
        CheckConstraint("processing_status IN ('UPLOADED','QUEUED','PROCESSING','COMPLETED','FAILED','ARCHIVED')", name="ck_document_versions_processing_status"),
        Index("uq_document_versions_one_active", "document_id", unique=True, postgresql_where=text("is_active")),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    document_id = Column(BigInteger, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    file_hash = Column(String(128), nullable=False)
    original_filename = Column(String(240), nullable=False, server_default="document")
    storage_path = Column(Text, nullable=False)
    uploaded_by = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    metadata_json = Column("metadata", JSONB, nullable=False, server_default="{}")
    processing_status = Column(String(20), nullable=False, server_default="UPLOADED")
    is_active = Column(Boolean, nullable=False, server_default="false")
    activated_at = Column(DateTime(timezone=True))
    total_pages = Column(Integer, nullable=False, server_default="0")
    extracted_pages = Column(Integer, nullable=False, server_default="0")
    total_chunks = Column(Integer, nullable=False, server_default="0")
    embedded_chunks = Column(Integer, nullable=False, server_default="0")
    document = relationship("Document", back_populates="versions", foreign_keys=[document_id])
    chunks = relationship("DocumentChunk", back_populates="document_version", cascade="all, delete-orphan")


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        UniqueConstraint("document_version_id", name="uq_ingestion_jobs_document_version"),
        CheckConstraint("status IN ('PENDING','PROCESSING','COMPLETED','FAILED','RETRY_PENDING','CANCELLED','QUEUED')", name="ck_ingestion_jobs_status"),
        Index("ix_ingestion_jobs_claim", "status", "created_at"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    document_version_id = Column(BigInteger, ForeignKey("document_versions.id"), nullable=False, index=True)
    status = Column(String(24), nullable=False, server_default="QUEUED")
    error_summary = Column(Text)
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    stage = Column(String(32), nullable=False, server_default="QUEUED")
    total_pages = Column(Integer, nullable=False, server_default="0")
    extracted_pages = Column(Integer, nullable=False, server_default="0")
    total_chunks = Column(Integer, nullable=False, server_default="0")
    embedded_chunks = Column(Integer, nullable=False, server_default="0")
    retry_count = Column(Integer, nullable=False, server_default="0")
    locked_by = Column(String(120))
    locked_at = Column(DateTime(timezone=True))


class ChatConversation(Base):
    __tablename__ = "chat_conversations"
    __table_args__ = (Index("ix_chat_conversations_owner_updated", "user_id", "updated_at"),)
    id = Column(BigInteger, Identity(), primary_key=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role_scope = Column(String(30), nullable=False)
    organization_id = Column(BigInteger, ForeignKey("organizations.id"))
    title = Column(String(160), nullable=False, server_default="New conversation")
    language = Column(String(12), nullable=False, server_default="en")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        Index("uq_chat_messages_turn_sender", "conversation_id", "turn_id", "sender_type",
              unique=True, postgresql_where=text("turn_id IS NOT NULL")),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    conversation_id = Column(BigInteger, ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_type = Column(String(20), nullable=False)
    content = Column(Text, nullable=False)
    source_metadata = Column(JSONB)
    turn_id = Column(String(36), nullable=True)
    response_status = Column(String(20), nullable=False, server_default="COMPLETED")
    language = Column(String(12), nullable=False, server_default="en")
    query_route = Column(String(20))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentExecution(Base):
    __tablename__ = "agent_executions"
    id = Column(BigInteger, Identity(), primary_key=True)
    thread_id = Column(String(200), index=True)
    request_id = Column(BigInteger, ForeignKey("relief_requests.id"), index=True)
    agent_name = Column(String(100), nullable=False)
    status = Column(String(30), nullable=False)
    input_summary = Column(JSONB)
    output_summary = Column(JSONB)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at = Column(DateTime(timezone=True))


class OperationalReport(Base):
    __tablename__ = "operational_reports"
    id = Column(BigInteger, Identity(), primary_key=True)
    report_type = Column(String(50), nullable=False)
    created_by = Column(BigInteger, ForeignKey("users.id"), nullable=False)
    parameters = Column(JSONB, nullable=False, server_default="{}")
    storage_path = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


PUBLIC_REFERENCE_SEQUENCES = {
    "citizen": (Sequence("rsq_cit_ref_seq", metadata=Base.metadata), "RSQ-CIT-"),
    "volunteer": (Sequence("rsq_vol_ref_seq", metadata=Base.metadata), "RSQ-VOL-"),
    "ngo": (Sequence("rsq_ngo_ref_seq", metadata=Base.metadata), "RSQ-NGO-"),
    "admin": (Sequence("rsq_adm_ref_seq", metadata=Base.metadata), "RSQ-ADM-"),
    "disaster": (Sequence("rsq_dis_ref_seq", metadata=Base.metadata), "RSQ-DIS-"),
    "request": (Sequence("rsq_req_ref_seq", metadata=Base.metadata), "RSQ-REQ-"),
    "allocation": (Sequence("rsq_alc_ref_seq", metadata=Base.metadata), "RSQ-ALC-"),
    "assignment": (Sequence("rsq_asg_ref_seq", metadata=Base.metadata), "RSQ-ASG-"),
}


def next_public_reference(connection, kind: str) -> str:
    """Allocate a permanent public reference from a PostgreSQL sequence."""
    try:
        sequence, prefix = PUBLIC_REFERENCE_SEQUENCES[kind]
    except KeyError as exc:
        raise ValueError(f"Unknown public reference kind: {kind}") from exc
    value = connection.execute(sequence.next_value()).scalar_one()
    return f"{prefix}{value:06d}"


_REFERENCE_MODEL_KINDS = {
    Citizen: "citizen",
    Volunteer: "volunteer",
    Organization: "ngo",
    DisasterEvent: "disaster",
    ReliefRequest: "request",
    Allocation: "allocation",
    Assignment: "assignment",
    # Emergency reports share the existing request sequence; no new global
    # public reference sequence is introduced in the disaster batch.
    EmergencyReport: "request",
}


@event.listens_for(Base, "before_insert", propagate=True)
def assign_public_reference(mapper, connection, target):
    """Use non-transactional PostgreSQL sequences; committed references never repeat."""
    kind = _REFERENCE_MODEL_KINDS.get(type(target))
    if kind and not target.public_reference_id:
        target.public_reference_id = next_public_reference(connection, kind)
    elif isinstance(target, User) and target.role.upper() == "ADMIN" and not target.public_reference_id:
        target.public_reference_id = next_public_reference(connection, "admin")


@event.listens_for(Base, "before_update", propagate=True)
def keep_public_reference_immutable(mapper, connection, target):
    from sqlalchemy import inspect
    if hasattr(target, "public_reference_id"):
        history = inspect(target).attrs.public_reference_id.history
        if history.has_changes():
            raise ValueError("Public reference IDs are immutable")
