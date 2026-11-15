
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import User
from app.core.dependencies import require_roles

from app.schemas.rag import (
    RAGSearchRequest,
    RAGSearchResponse,
    RAGAskRequest,
    RAGAskResponse
)

from app.services.retrieval_service import (
    retrieve_relevant_chunks
)

from app.services.rag_service import (
    generate_rag_answer
)


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/rag",
    tags=["RAG"]
)


@router.post(
    "/search",
    response_model=RAGSearchResponse
)
def search_documents(
    payload: RAGSearchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    """
    Search authorized document chunks using
    NVIDIA embeddings and PostgreSQL pgvector.

    Restricted to ADMIN and RELIEF_COORDINATOR.
    """

    try:
        results = retrieve_relevant_chunks(
            db=db,
            query=payload.query,
            current_user=current_user,
            top_k=payload.top_k,
            document_id=payload.document_id
        )

        return RAGSearchResponse(
            query=payload.query,
            total_results=len(results),
            results=results
        )

    except PermissionError as error:
        logger.warning(
            "RAG search access denied for user %s: %s",
            current_user.id,
            error
        )

        raise HTTPException(
            status_code=403,
            detail="Document access denied"
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception:
        logger.exception("RAG document search failed")

        raise HTTPException(
            status_code=500,
            detail="Document search failed"
        )


@router.post(
    "/ask",
    response_model=RAGAskResponse
)
def ask_documents(
    payload: RAGAskRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    )
):
    """
    Generate a grounded AI answer from authorized
    document chunks using NVIDIA and pgvector.

    Restricted to ADMIN and RELIEF_COORDINATOR.
    """

    try:
        result = generate_rag_answer(
            db=db,
            question=payload.question,
            current_user=current_user,
            top_k=payload.top_k,
            document_id=payload.document_id
        )

        return RAGAskResponse(**result)

    except PermissionError as error:
        logger.warning(
            "RAG answer access denied for user %s: %s",
            current_user.id,
            error
        )

        raise HTTPException(
            status_code=403,
            detail="Document access denied"
        )

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception:
        logger.exception("RAG answer generation failed")

        raise HTTPException(
            status_code=500,
            detail="RAG answer generation failed"
        )
