
from sqlalchemy import Column, Integer, String, Text, Boolean, DateTime, JSON, ForeignKey, CheckConstraint, func, Float
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector


from app.database.database import Base


# 1. USERS

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(100), nullable=False)
    email = Column(String(150), unique=True, nullable=False)
    phone = Column(String(20), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    citizen_profiles = relationship("Citizen", back_populates="user")
    volunteer_profiles = relationship("Volunteer", back_populates="user")
    managed_shelters = relationship("Shelter", back_populates="manager")
    approved_allocations = relationship("Allocation", back_populates="approver")
    approval_decisions = relationship("ApprovalRequest", back_populates="approver")
    uploaded_documents = relationship("Document", back_populates="uploader")
    audit_logs = relationship("AuditLog", back_populates="user")


# 2. ORGANIZATIONS

class Organization(Base):
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    registration_number = Column(String(100), unique=True, nullable=True)
    description = Column(Text, nullable=True)
    address = Column(Text, nullable=False)
    contact_email = Column(String(150), nullable=False)
    contact_phone = Column(String(20), nullable=False)
    verification_status = Column(String(30), default="PENDING", nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    volunteers = relationship("Volunteer", back_populates="organization")
    inventories = relationship("Inventory", back_populates="organization")
    vehicles = relationship("Vehicle", back_populates="organization")
    documents = relationship("Document", back_populates="organization")


class OrganizationApplicant(Base):
    """Associate one applicant with the organization submitted for review."""
    __tablename__ = "organization_applicants"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False, unique=True)


# 3. CITIZENS

class Citizen(Base):
    __tablename__ = "citizens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    address = Column(Text, nullable=True)
    location = Column(String(200), nullable=False)
    emergency_contact = Column(String(20), nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    user = relationship("User", back_populates="citizen_profiles")
    relief_requests = relationship("ReliefRequest", back_populates="citizen")


# 4. VOLUNTEERS

class Volunteer(Base):
    __tablename__ = "volunteers"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    skills = Column(JSON, nullable=True)
    training_details = Column(Text, nullable=True)
    availability_status = Column(String(30), default="AVAILABLE", nullable=False)
    verification_status = Column(String(30), default="PENDING", nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    user = relationship("User", back_populates="volunteer_profiles")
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
    )


    id = Column(Integer, primary_key=True, index=True)
    event_name = Column(String(150), nullable=False)
    disaster_type = Column(String(50), nullable=False)
    description = Column(Text, nullable=True)
    affected_location = Column(String(200), nullable=False)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    severity = Column(String(30), nullable=False)
    status = Column(String(30), default="ACTIVE", nullable=False)
    started_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    relief_requests = relationship("ReliefRequest", back_populates="disaster")


# 6. SHELTERS

class Shelter(Base):
    __tablename__ = "shelters"

    
    __table_args__ = (
        CheckConstraint("total_capacity > 0"),
        CheckConstraint("current_occupancy >= 0"),
        CheckConstraint("current_occupancy <= total_capacity"),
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
    )



    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    address = Column(Text, nullable=False)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    manager_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    total_capacity = Column(Integer, nullable=False)
    current_occupancy = Column(Integer, default=0, nullable=False)
    facilities = Column(JSON, nullable=True)
    status = Column(String(30), default="ACTIVE", nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    manager = relationship("User", back_populates="managed_shelters")
    allocations = relationship("Allocation", back_populates="shelter")


# 7. RESOURCES

class Resource(Base):
    __tablename__ = "resources"

    id = Column(Integer, primary_key=True, index=True)
    resource_name = Column(String(100), nullable=False)
    category = Column(String(50), nullable=False)
    unit = Column(String(30), nullable=False)
    description = Column(Text, nullable=True)

    inventories = relationship("Inventory", back_populates="resource")


# 8. INVENTORY

class Inventory(Base):
    __tablename__ = "inventory"

    __table_args__ = (
        CheckConstraint("available_quantity >= 0"),
        CheckConstraint("reserved_quantity >= 0")
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    resource_id = Column(Integer, ForeignKey("resources.id"), nullable=False)
    available_quantity = Column(Integer, default=0, nullable=False)
    reserved_quantity = Column(Integer, default=0, nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    organization = relationship("Organization", back_populates="inventories")
    resource = relationship("Resource", back_populates="inventories")


# 9. VEHICLES

class Vehicle(Base):
    __tablename__ = "vehicles"

    __table_args__ = (
        CheckConstraint("seating_capacity > 0"),
    )

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    volunteer_id = Column(Integer, ForeignKey("volunteers.id"), nullable=True)
    vehicle_type = Column(String(50), nullable=False)
    registration_number = Column(String(30), unique=True, nullable=True)
    seating_capacity = Column(Integer, nullable=False)
    availability_status = Column(String(30), default="AVAILABLE", nullable=False)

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
    )


    id = Column(Integer, primary_key=True, index=True)
    citizen_id = Column(Integer, ForeignKey("citizens.id"), nullable=False)
    disaster_id = Column(Integer, ForeignKey("disaster_events.id"), nullable=False)
    description = Column(Text, nullable=False)
    location = Column(String(200), nullable=False)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    people_count = Column(Integer, nullable=False)
    assistance_type = Column(JSON, nullable=False)
    priority = Column(String(30), default="MEDIUM", nullable=False)
    status = Column(String(30), default="PENDING", nullable=False)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    citizen = relationship("Citizen", back_populates="relief_requests")
    disaster = relationship("DisasterEvent", back_populates="relief_requests")
    allocations = relationship("Allocation", back_populates="request")
    approval_requests = relationship("ApprovalRequest", back_populates="request")


# 11. ALLOCATIONS

class Allocation(Base):
    __tablename__ = "allocations"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(Integer, ForeignKey("relief_requests.id"), nullable=False)
    shelter_id = Column(Integer, ForeignKey("shelters.id"), nullable=True)
    volunteer_id = Column(Integer, ForeignKey("volunteers.id"), nullable=True)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=False)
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

    id = Column(Integer, primary_key=True, index=True)
    workflow_id = Column(String(100), nullable=False)
    request_id = Column(Integer, ForeignKey("relief_requests.id"), nullable=False)
    approval_type = Column(String(50), nullable=False)
    proposed_plan = Column(JSON, nullable=False)
    approved_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    decision = Column(String(30), default="PENDING", nullable=False)
    remarks = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    decided_at = Column(DateTime, nullable=True)

    request = relationship("ReliefRequest", back_populates="approval_requests")
    approver = relationship("User", back_populates="approval_decisions")


# 13. DOCUMENTS

class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    document_name = Column(String(200), nullable=False)
    file_path = Column(Text, nullable=False)
    document_type = Column(String(50), nullable=False)
    access_level = Column(String(30), nullable=False)
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, server_default=func.now())

    organization = relationship("Organization", back_populates="documents")
    uploader = relationship("User", back_populates="uploaded_documents")
    chunks = relationship("DocumentChunk", back_populates="document", cascade="all, delete-orphan")


# 14. DOCUMENT CHUNKS

class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id = Column(Integer, primary_key=True, index=True)
    document_id = Column(Integer, ForeignKey("documents.id"), nullable=False)
    organization_id = Column(Integer, nullable=True)
    chunk_content = Column(Text, nullable=False)
    embedding = Column(Vector(2048), nullable=False)
    page_number = Column(Integer, nullable=True)
    chunk_metadata = Column("metadata", JSONB, nullable=True)

    document = relationship("Document", back_populates="chunks")


# 15. AGENT RUNS

class AgentRun(Base):
    __tablename__ = "agent_runs"

    id = Column(Integer, primary_key=True, index=True)
    workflow_id = Column(String(100), nullable=False)
    agent_name = Column(String(100), nullable=False)
    request_id = Column(Integer, nullable=True)
    execution_status = Column(String(30), nullable=False)
    input_data = Column(JSON, nullable=True)
    output_data = Column(JSON, nullable=True)
    started_at = Column(DateTime, server_default=func.now())
    completed_at = Column(DateTime, nullable=True)


# 16. AUDIT LOGS

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(String(100), nullable=False)
    entity_type = Column(String(100), nullable=False)
    entity_id = Column(Integer, nullable=True)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime, server_default=func.now())

    user = relationship("User", back_populates="audit_logs")


# 17. NOTIFICATIONS

class Notification(Base):
    __tablename__ = "notifications"

    id = Column(
        Integer,
        primary_key=True,
        index=True,
    )

    user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False,
        index=True,
    )

    request_id = Column(
        Integer,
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
