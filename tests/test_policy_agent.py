
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.database.database import engine
from database_safety import assert_application_test_database
from app.models.models import (
    User,
    Citizen,
    DisasterEvent,
    ReliefRequest,
    Document,
    Allocation,
    ApprovalRequest,
)
from app.schemas.policy_agent import PolicyAgentResult
from app.ai.agents.policy_agent import (
    analyze_policy_request,
    build_policy_graph,
)

import app.ai.agents.policy_agent as policy_module


QUESTION = "What approval is required before allocation?"


@pytest.fixture
def policy_test_data():
    # Only use the dedicated test database.
    assert_application_test_database(engine)

    test_engine = create_engine(
        engine.url.set(database="resqnet_test_db")
    )

    try:
        with test_engine.connect() as connection:
            # Begin transaction before any SQL query.
            transaction = connection.begin()

            try:
                actual_db = connection.exec_driver_sql(
                    "SELECT current_database()"
                ).scalar()

                assert actual_db == "resqnet_test_db"

                with Session(
                    bind=connection,
                    join_transaction_mode="create_savepoint",
                ) as db:
                    unique = uuid4().hex[:12]

                    owner = User(
                        full_name="Policy Test User",
                        email=f"policy-{unique}@example.com",
                        phone=str(
                            8000000000
                            + int(unique[:8], 16) % 1000000000
                        ),
                        hashed_password="test-only",
                        role="CITIZEN",
                        is_active=True,
                    )

                    other_user = User(
                        full_name="Other Policy User",
                        email=f"other-policy-{unique}@example.com",
                        phone=str(
                            9000000000
                            + int(unique[:8], 16) % 1000000000
                        ),
                        hashed_password="test-only",
                        role="CITIZEN",
                        is_active=True,
                    )

                    db.add_all([owner, other_user])
                    db.flush()

                    citizen = Citizen(
                        user_id=owner.id,
                        location="Test Area",
                    )

                    disaster = DisasterEvent(
                        event_name="Policy Test Flood",
                        disaster_type="FLOOD",
                        affected_location="Test Area",
                        severity="HIGH",
                        status="ACTIVE",
                        started_at=datetime.now(timezone.utc),
                    )

                    db.add_all([citizen, disaster])
                    db.flush()

                    request = ReliefRequest(
                        citizen_id=citizen.id,
                        disaster_id=disaster.id,
                        description="Emergency supplies needed",
                        location="Test Area",
                        people_count=10,
                        assistance_type=["FOOD", "WATER"],
                    )

                    own_document = Document(
                        document_name="Test Relief Policy",
                        document_type="POLICY",
                        file_path="test-policy.pdf",
                        access_level="PRIVATE",
                        uploaded_by=owner.id,
                    )

                    other_document = Document(
                        document_name="Other User Policy",
                        document_type="POLICY",
                        file_path="other-policy.pdf",
                        access_level="PRIVATE",
                        uploaded_by=other_user.id,
                    )

                    db.add_all([
                        request,
                        own_document,
                        other_document,
                    ])
                    db.flush()

                    yield {
                        "db": db,
                        "request_id": request.id,
                        "document_id": own_document.id,
                        "other_document_id": other_document.id,
                        "user": owner,
                    }

            finally:
                if transaction.is_active:
                    transaction.rollback()

    finally:
        test_engine.dispose()


def fake_rag_response(data):
    return {
        "question": QUESTION,
        "answer": (
            "The retrieved excerpt describes an "
            "approval requirement [1]."
        ),
        "sources": [
            {
                "reference": "[1]",
                "chunk_id": 101,
                "document_id": data["document_id"],
                "document_name": "Test Relief Policy",
                "page_number": 2,
                "similarity_score": 0.85,
            }
        ],
    }


def run_policy(data):
    return analyze_policy_request(
        db=data["db"],
        request_id=data["request_id"],
        document_id=data["document_id"],
        question=QUESTION,
        current_user=data["user"],
    )


def test_policy_rag_integration(
    policy_test_data,
    monkeypatch,
):
    data = policy_test_data
    captured = {}

    def mock_rag(**kwargs):
        captured.update(kwargs)
        return fake_rag_response(data)

    monkeypatch.setattr(
        policy_module,
        "generate_rag_answer",
        mock_rag,
    )

    result = run_policy(data)

    assert isinstance(result, PolicyAgentResult)
    assert result.request_id == data["request_id"]
    assert result.document_id == data["document_id"]
    assert result.evidence_found is True
    assert result.requires_human_review is True

    assert captured["document_id"] == data["document_id"]
    assert captured["current_user"].id == data["user"].id
    assert captured["top_k"] == 5

    print("Policy RAG integration: PASS")


def test_source_references(
    policy_test_data,
    monkeypatch,
):
    data = policy_test_data

    monkeypatch.setattr(
        policy_module,
        "generate_rag_answer",
        lambda **kwargs: fake_rag_response(data),
    )

    result = run_policy(data)

    assert len(result.sources) == 1

    source = result.sources[0]

    assert source.reference == "[1]"
    assert source.chunk_id == 101
    assert source.document_id == data["document_id"]
    assert source.page_number == 2

    print("Policy source references: PASS")


def test_missing_policy_evidence(
    policy_test_data,
    monkeypatch,
):
    data = policy_test_data

    monkeypatch.setattr(
        policy_module,
        "generate_rag_answer",
        lambda **kwargs: {
            "question": QUESTION,
            "answer": "No relevant information found.",
            "sources": [],
        },
    )

    result = run_policy(data)

    assert result.sources == []
    assert result.evidence_found is False
    assert "policy_evidence" in result.missing_information
    assert result.requires_human_review is True

    print("Missing policy evidence: PASS")


def test_cross_document_source_rejected(
    policy_test_data,
    monkeypatch,
):
    data = policy_test_data

    def wrong_document(**kwargs):
        response = fake_rag_response(data)

        response["sources"][0]["document_id"] = (
            data["other_document_id"]
        )

        return response

    monkeypatch.setattr(
        policy_module,
        "generate_rag_answer",
        wrong_document,
    )

    with pytest.raises(
        ValueError,
        match="another document",
    ):
        run_policy(data)

    print("Cross-document source rejection: PASS")


def test_document_access_denied(policy_test_data):
    """
    Use the actual retrieval authorization check.
    No NVIDIA call should occur because access
    is denied before embeddings are generated.
    """

    data = policy_test_data

    with pytest.raises(
        PermissionError,
        match="access denied",
    ):
        analyze_policy_request(
            db=data["db"],
            request_id=data["request_id"],
            document_id=data["other_document_id"],
            question=QUESTION,
            current_user=data["user"],
        )

    print("Document authorization: PASS")


def test_invalid_policy_request(policy_test_data):
    data = policy_test_data

    with pytest.raises(ValueError, match="positive"):
        analyze_policy_request(
            data["db"],
            -1,
            data["document_id"],
            QUESTION,
            data["user"],
        )

    with pytest.raises(ValueError, match="positive"):
        analyze_policy_request(
            data["db"],
            data["request_id"],
            0,
            QUESTION,
            data["user"],
        )

    with pytest.raises(ValueError, match="Question"):
        analyze_policy_request(
            data["db"],
            data["request_id"],
            data["document_id"],
            "   ",
            data["user"],
        )

    with pytest.raises(ValueError, match="top_k"):
        analyze_policy_request(
            data["db"],
            data["request_id"],
            data["document_id"],
            QUESTION,
            data["user"],
            top_k=21,
        )

    with pytest.raises(PermissionError):
        analyze_policy_request(
            data["db"],
            data["request_id"],
            data["document_id"],
            QUESTION,
            None,
        )

    print("Policy input validation: PASS")


def test_langgraph_execution(
    policy_test_data,
    monkeypatch,
):
    data = policy_test_data

    monkeypatch.setattr(
        policy_module,
        "generate_rag_answer",
        lambda **kwargs: fake_rag_response(data),
    )

    graph = build_policy_graph(data["db"])

    state = graph.invoke({
        "request_id": data["request_id"],
        "document_id": data["document_id"],
        "question": QUESTION,
        "current_user": data["user"],
        "top_k": 5,
    })

    result = PolicyAgentResult.model_validate(
        state["result"]
    )

    assert result.request_id == data["request_id"]
    assert result.evidence_found is True
    assert result.requires_human_review is True

    print("Policy LangGraph execution: PASS")


def test_no_database_modifications(
    policy_test_data,
    monkeypatch,
):
    data = policy_test_data
    db = data["db"]

    monkeypatch.setattr(
        policy_module,
        "generate_rag_answer",
        lambda **kwargs: fake_rag_response(data),
    )

    def snapshot():
        db.flush()
        db.expire_all()

        request = db.get(
            ReliefRequest,
            data["request_id"],
        )

        return {
            "request_status": request.status,
            "allocations": db.scalar(
                select(func.count()).select_from(
                    Allocation
                )
            ),
            "approvals": db.scalar(
                select(func.count()).select_from(
                    ApprovalRequest
                )
            ),
        }

    before = snapshot()

    run_policy(data)

    after = snapshot()

    assert before == after

    print("Policy database unchanged: PASS")
