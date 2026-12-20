
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from sqlalchemy.orm import Session

from app.models.models import ReliefRequest, User
from app.services.rag_service import generate_rag_answer
from app.schemas.policy_agent import (
    PolicyAgentResult,
    PolicySource,
)
from app.core.safe_tracing import traced


class PolicyAgentState(TypedDict, total=False):
    request_id: int
    document_id: int
    question: str
    top_k: int
    current_user: User
    answer: str
    sources: list[dict]
    missing_information: list[str]
    result: PolicyAgentResult


def build_policy_graph(db: Session):
    """
    Build the LangGraph Policy Agent.

    Uses existing authorized RAG infrastructure.
    Does not approve requests or modify allocations.
    """

    def validate_request(state: PolicyAgentState) -> dict:
        request_id = state["request_id"]
        document_id = state.get("document_id")
        question = state["question"]
        top_k = state["top_k"]
        current_user = state["current_user"]

        if (
            not isinstance(request_id, int)
            or isinstance(request_id, bool)
            or request_id <= 0
        ):
            raise ValueError("request_id must be positive")

        if document_id is not None and (not isinstance(document_id, int) or isinstance(document_id, bool) or document_id <= 0):
            raise ValueError("document_id must be positive")

        if not isinstance(question, str):
            raise ValueError("Question must be a string")

        question = question.strip()

        if not question or len(question) > 2000:
            raise ValueError(
                "Question must contain 1 to 2000 characters"
            )

        if (
            not isinstance(top_k, int)
            or isinstance(top_k, bool)
            or not 1 <= top_k <= 20
        ):
            raise ValueError("top_k must be between 1 and 20")

        if current_user is None:
            raise PermissionError(
                "Authentication is required"
            )

        if not current_user.is_active:
            raise PermissionError(
                "Inactive users cannot access policies"
            )

        request = db.get(ReliefRequest, request_id)

        if request is None:
            raise ValueError(
                f"Relief request {request_id} not found"
            )

        # Document authorization is enforced by the
        # existing retrieval service.
        #
        # The caller must independently authorize access
        # to this relief request before invoking the agent.

        return {
            "question": question,
            "missing_information": [],
        }

    def retrieve_policy(state: PolicyAgentState) -> dict:
        """
        Reuse existing NVIDIA RAG implementation.

        Shared retrieval enforces active-version and role
        authorization before ranking, whether scoped to one
        selected document or searching applicable active policy.
        """

        rag_result = generate_rag_answer(
            db=db,
            question=state["question"],
            current_user=state["current_user"],
            top_k=state["top_k"],
            document_id=state.get("document_id"),
            # Retrieval derives disaster, assistance category and location
            # from this persisted request; the caller cannot spoof context.
            relief_request_id=state["request_id"],
        )

        sources = rag_result["sources"]

        # Fail closed if an unexpected source is returned.
        for source in sources:
            if state.get("document_id") is not None and source["document_id"] != state["document_id"]:
                raise ValueError(
                    "RAG returned a source from another document"
                )

        missing = list(state["missing_information"])

        if not sources:
            missing.append("policy_evidence")

        return {
            "answer": rag_result["answer"],
            "sources": sources,
            "missing_information": missing,
        }

    def create_result(state: PolicyAgentState) -> dict:
        sources = [
            PolicySource.model_validate(source)
            for source in state["sources"]
        ]

        result = PolicyAgentResult(
            request_id=state["request_id"],
            document_id=state.get("document_id"),
            question=state["question"],
            answer=state["answer"],
            sources=sources,
            evidence_found=bool(sources),
            missing_information=state["missing_information"],
            requires_human_review=True,
        )

        return {"result": result}

    graph = StateGraph(PolicyAgentState)

    graph.add_node(
        "validate_request",
        validate_request,
    )

    graph.add_node(
        "retrieve_policy",
        retrieve_policy,
    )

    graph.add_node(
        "create_result",
        create_result,
    )

    graph.add_edge(START, "validate_request")
    graph.add_edge("validate_request", "retrieve_policy")
    graph.add_edge("retrieve_policy", "create_result")
    graph.add_edge("create_result", END)

    return graph.compile()


@traced("agent.policy")
def analyze_policy_request(
    db: Session,
    request_id: int,
    document_id: int | None,
    question: str,
    current_user: User,
    top_k: int = 5,
) -> PolicyAgentResult:
    """
    Generate advisory guidance from one selected policy
    document using existing authenticated RAG services.

    The caller must authorize the relief request and
    confirm that the document is an applicable policy.

    Does not approve allocations or modify records.
    """

    graph = build_policy_graph(db)

    final_state = graph.invoke({
        "request_id": request_id,
        "document_id": document_id,
        "question": question,
        "current_user": current_user,
        "top_k": top_k,
    })

    return PolicyAgentResult.model_validate(
        final_state["result"]
    )
