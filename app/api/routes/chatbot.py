"""Authenticated conversation management and shared role-aware chatbot API."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.database.db import get_db
from app.models.models import ChatConversation, ChatMessage, Organization, User
from app.schemas.chatbot import (
    ChatMessageCreate, ChatMessageResponse, ChatTurnResponse,
    ConversationCreate, ConversationHistory, ConversationRename,
    ConversationSummary,
)
from app.services.auth_service import enforce_rate_limit
from app.services.chatbot_service import (
    ROLE_POLICY, _organization_context, detect_language, execute_chat_turn, max_history_messages, normalize_role,
    sanitize_chat_text,
)

router = APIRouter(prefix="/chat", tags=["Role-based AI Assistants"])
logger = logging.getLogger(__name__)
TURN_STALE_AFTER = timedelta(minutes=2)
_PUBLIC_CHAT_ROUTES = frozenset({
    "RAG", "OPERATIONAL", "HYBRID", "GENERAL", "CAPABILITY", "GUIDANCE",
    "EMERGENCY", "CLARIFICATION", "RESTRICTED",
})


def _active_identity(db: Session, user: User) -> tuple[str, Organization | None]:
    role = normalize_role(user.role)
    if role not in ROLE_POLICY:
        raise HTTPException(status_code=403, detail="Chat assistant is not available for this role")
    organization = _organization_context(db, user) if role == "NGO" else None
    return role, organization


def _owned_conversation(db: Session, user: User, conversation_id: int, *, lock: bool = False) -> tuple[ChatConversation, Organization | None]:
    role, organization = _active_identity(db, user)
    query = db.query(ChatConversation).filter(
        ChatConversation.id == conversation_id,
        ChatConversation.user_id == user.id,
        ChatConversation.role_scope == role,
    )
    conversation = query.with_for_update().first() if lock else query.first()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if role == "NGO" and conversation.organization_id != (organization.id if organization else None):
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation, organization


def _message_response(message: ChatMessage) -> ChatMessageResponse:
    metadata = message.source_metadata if isinstance(message.source_metadata, dict) else None
    return ChatMessageResponse(
        id=message.id, turn_id=UUID(message.turn_id), sender_type=message.sender_type, content=message.content,
        response_status=message.response_status, language=message.language,
        query_route=message.query_route, source_metadata=metadata,
        created_at=message.created_at,
    )


def _enforce_chat_limit(db: Session, request: Request, user: User, scope: str,
                       *, limit: int = 60) -> None:
    enforce_rate_limit(db, request, scope=scope, identity=str(user.id),
                       limit=limit, window_seconds=3600, block_seconds=900)


def _turn_response(conversation: ChatConversation, user_message: ChatMessage,
                   assistant_message: ChatMessage, *, pending_seconds: int | None = None) -> ChatTurnResponse:
    metadata = assistant_message.source_metadata if isinstance(assistant_message.source_metadata, dict) else {}
    route = assistant_message.query_route or "CLARIFICATION"
    if route not in _PUBLIC_CHAT_ROUTES:
        route = "CLARIFICATION"
    return ChatTurnResponse(
        conversation_id=conversation.id, turn_id=UUID(assistant_message.turn_id),
        user_message=_message_response(user_message), assistant_message=_message_response(assistant_message),
        route=route, language=assistant_message.language,
        citations=metadata.get("citations", []),
        operational_sources=metadata.get("operational_sources", []),
        operational_facts=metadata.get("operational_facts", []),
        limitations=metadata.get("limitations", []), retry_after_seconds=pending_seconds,
    )


def _prior_history(db: Session, conversation_id: int, before_message_id: int) -> list[dict[str, str]]:
    history_limit = max_history_messages()
    if history_limit == 0:
        return []
    messages = db.query(ChatMessage).filter(
        ChatMessage.conversation_id == conversation_id,
        ChatMessage.id < before_message_id,
        ChatMessage.response_status.in_(["COMPLETED", "FALLBACK"]),
        ChatMessage.sender_type.in_(["USER", "ASSISTANT"]),
    ).order_by(ChatMessage.id.desc()).limit(history_limit).all()
    return [{"role": "assistant" if item.sender_type == "ASSISTANT" else "user",
             "content": item.content} for item in reversed(messages)]


def _complete_turn(db: Session, user: User, conversation: ChatConversation,
                   organization: Organization | None, user_message: ChatMessage,
                   assistant_message: ChatMessage, requested_language: str,
                   unsafe_location: bool) -> ChatTurnResponse:
    history = _prior_history(db, conversation.id, user_message.id)
    try:
        output = execute_chat_turn(
            db=db, user=user, organization=organization,
            text=user_message.content, language=requested_language,
            history=history, unsafe_location=unsafe_location,
        )
        assistant_message.content = output["answer"]
        assistant_message.language = output["language"]
        assistant_message.query_route = output["route"]
        assistant_message.response_status = output["response_status"]
        assistant_message.source_metadata = output["metadata"]
        assistant_message.updated_at = datetime.now(timezone.utc)
        conversation.language = output["language"]
        conversation.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(user_message)
        db.refresh(assistant_message)
        db.refresh(conversation)
        logger.info("chat_turn_completed role=%s route=%s status=%s language=%s correlation=%s",
                    normalize_role(user.role), assistant_message.query_route,
                    assistant_message.response_status, assistant_message.language,
                    assistant_message.turn_id)
        return _turn_response(conversation, user_message, assistant_message)
    except Exception:
        db.rollback()
        # Keep a durable retryable failure without returning provider or SQL
        # exception details, which may contain private inputs or credentials.
        try:
            assistant_message = db.get(ChatMessage, assistant_message.id)
            user_message = db.get(ChatMessage, user_message.id)
            conversation = db.get(ChatConversation, conversation.id)
            if assistant_message is None or user_message is None or conversation is None:
                raise RuntimeError("turn persistence unavailable")
            assistant_message.content = "I could not complete this response using current authorized information. You can retry or use the existing ResQNet operation."
            assistant_message.response_status = "FAILED"
            assistant_message.query_route = "CLARIFICATION"
            assistant_message.source_metadata = {"response_status": "FAILED", "safe_error": "CHAT_TURN_FAILED", "limitations": ["No operation was performed."]}
            assistant_message.updated_at = datetime.now(timezone.utc)
            db.commit()
            logger.warning("chat_turn_failed role=%s failure_code=CHAT_TURN_FAILED correlation=%s",
                           normalize_role(user.role), assistant_message.turn_id)
            return _turn_response(conversation, user_message, assistant_message)
        except Exception:
            db.rollback()
            raise HTTPException(status_code=503, detail="Chat response could not be saved; retry this turn") from None


@router.get("/permissions")
def chatbot_permissions(request: Request, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_read")
    role, _ = _active_identity(db, current_user)
    return {"assistant": ROLE_POLICY[role]["assistant"], "role": role,
            "read_only": True, "allowed_tools": sorted(ROLE_POLICY[role]["tools"]),
            "conversation_management": ["create", "list", "read_own", "rename", "clear", "delete", "retry_failed_turn"]}


@router.post("/conversations", response_model=ConversationSummary, status_code=status.HTTP_201_CREATED)
def create_conversation(payload: ConversationCreate, request: Request, current_user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_write", limit=30)
    role, organization = _active_identity(db, current_user)
    raw_title = payload.title or "New conversation"
    title, unsafe = sanitize_chat_text(raw_title)
    if unsafe:
        title = "Private conversation"
    if payload.title is None:
        title = "New conversation"
    conversation = ChatConversation(
        user_id=current_user.id, role_scope=role,
        organization_id=organization.id if organization else None,
        title=title[:160], language=payload.language,
    )
    db.add(conversation)
    db.commit()
    db.refresh(conversation)
    return ConversationSummary.model_validate(conversation)


@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(request: Request, current_user: User = Depends(get_current_user), db: Session = Depends(get_db),
                       limit: int = Query(30, ge=1, le=100), before_id: int | None = Query(None, gt=0)):
    _enforce_chat_limit(db, request, current_user, "chat_read")
    role, organization = _active_identity(db, current_user)
    query = db.query(ChatConversation).filter(
        ChatConversation.user_id == current_user.id,
        ChatConversation.role_scope == role,
        ChatConversation.organization_id == (organization.id if organization else None),
    )
    if before_id:
        query = query.filter(ChatConversation.id < before_id)
    rows = query.order_by(ChatConversation.updated_at.desc(), ChatConversation.id.desc()).limit(limit).all()
    return [ConversationSummary.model_validate(item) for item in rows]


@router.get("/conversations/{conversation_id}", response_model=ConversationHistory)
def get_conversation(conversation_id: int, request: Request, current_user: User = Depends(get_current_user),
                     db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=100),
                     before_id: int | None = Query(None, gt=0)):
    _enforce_chat_limit(db, request, current_user, "chat_read")
    conversation, _ = _owned_conversation(db, current_user, conversation_id)
    query = db.query(ChatMessage).filter(ChatMessage.conversation_id == conversation.id)
    if before_id:
        query = query.filter(ChatMessage.id < before_id)
    rows = query.order_by(ChatMessage.id.desc()).limit(limit).all()
    next_before = rows[-1].id if len(rows) == limit else None
    return ConversationHistory(
        conversation=ConversationSummary.model_validate(conversation),
        messages=[_message_response(row) for row in reversed(rows)], next_before_id=next_before,
    )


@router.post("/conversations/{conversation_id}/messages", response_model=ChatTurnResponse)
def send_message(conversation_id: int, payload: ChatMessageCreate, request: Request,
                 response: Response, current_user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_message", limit=30)
    conversation, organization = _owned_conversation(db, current_user, conversation_id, lock=True)
    role, _ = _active_identity(db, current_user)
    safe_text, unsafe_location = sanitize_chat_text(payload.content)
    language = payload.language
    if language == "auto":
        # Auto mode must identify each turn independently. Reusing a previous
        # conversation language caused a later Telugu/Hindi message to receive
        # the prior turn's language instead of matching the current text.
        language = detect_language(payload.content)
    turn = str(payload.turn_id)
    user_message = db.query(ChatMessage).filter_by(conversation_id=conversation.id, turn_id=turn, sender_type="USER").first()
    assistant_message = db.query(ChatMessage).filter_by(conversation_id=conversation.id, turn_id=turn, sender_type="ASSISTANT").first()
    if user_message is not None:
        if user_message.content != safe_text or user_message.language not in {language, "auto"}:
            db.rollback()
            raise HTTPException(status_code=409, detail="This turn identifier was already used with different content")
        if assistant_message is None:
            db.rollback()
            raise HTTPException(status_code=409, detail="The saved turn is incomplete; use the retry operation")
        if assistant_message.response_status in {"PROCESSING", "ACCEPTED"} and assistant_message.updated_at > datetime.now(timezone.utc) - TURN_STALE_AFTER:
            response.status_code = status.HTTP_202_ACCEPTED
            return _turn_response(conversation, user_message, assistant_message, pending_seconds=5)
        if assistant_message.response_status in {"COMPLETED", "FALLBACK"}:
            return _turn_response(conversation, user_message, assistant_message)
        assistant_message.response_status = "PROCESSING"
        assistant_message.content = ""
        assistant_message.updated_at = datetime.now(timezone.utc)
        db.commit()
        return _complete_turn(db, current_user, conversation, organization, user_message,
                              assistant_message, language, unsafe_location)

    user_message = ChatMessage(
        conversation_id=conversation.id, sender_type="USER", content=safe_text,
        turn_id=turn, response_status="ACCEPTED", language=language,
        source_metadata={"private_location_omitted": unsafe_location},
    )
    assistant_message = ChatMessage(
        conversation_id=conversation.id, sender_type="ASSISTANT", content="",
        turn_id=turn, response_status="PROCESSING", language="en",
        source_metadata={"response_status": "PROCESSING"},
    )
    conversation.updated_at = datetime.now(timezone.utc)
    if conversation.title == "New conversation":
        conversation.title = safe_text[:80] if not unsafe_location else "Private conversation"
    db.add_all([user_message, assistant_message])
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=409, detail="This turn could not be recorded; retry with the same turn identifier") from None
    db.refresh(user_message)
    db.refresh(assistant_message)
    db.refresh(conversation)
    return _complete_turn(db, current_user, conversation, organization, user_message,
                          assistant_message, language, unsafe_location)


@router.post("/conversations/{conversation_id}/messages/{turn_id}/retry", response_model=ChatTurnResponse)
def retry_message(conversation_id: int, turn_id: UUID, request: Request, response: Response,
                  current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_retry", limit=8)
    conversation, organization = _owned_conversation(db, current_user, conversation_id, lock=True)
    turn = str(turn_id)
    user_message = db.query(ChatMessage).filter_by(conversation_id=conversation.id, turn_id=turn, sender_type="USER").first()
    assistant_message = db.query(ChatMessage).filter_by(conversation_id=conversation.id, turn_id=turn, sender_type="ASSISTANT").with_for_update().first()
    if user_message is None or assistant_message is None:
        raise HTTPException(status_code=404, detail="Chat turn not found")
    if assistant_message.response_status in {"COMPLETED"}:
        raise HTTPException(status_code=409, detail="Completed turns cannot be retried")
    if assistant_message.response_status in {"PROCESSING", "ACCEPTED"} and assistant_message.updated_at > datetime.now(timezone.utc) - TURN_STALE_AFTER:
        response.status_code = status.HTTP_202_ACCEPTED
        return _turn_response(conversation, user_message, assistant_message, pending_seconds=5)
    assistant_message.response_status = "PROCESSING"
    assistant_message.content = ""
    assistant_message.source_metadata = {"response_status": "PROCESSING"}
    assistant_message.updated_at = datetime.now(timezone.utc)
    db.commit()
    selected_language = user_message.language
    unsafe = bool((user_message.source_metadata or {}).get("private_location_omitted"))
    return _complete_turn(db, current_user, conversation, organization, user_message,
                          assistant_message, selected_language, unsafe)


@router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
def rename_conversation(conversation_id: int, payload: ConversationRename, request: Request,
                        current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_write", limit=30)
    conversation, _ = _owned_conversation(db, current_user, conversation_id, lock=True)
    title, unsafe = sanitize_chat_text(payload.title)
    conversation.title = "Private conversation" if unsafe else title[:160]
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(conversation)
    return ConversationSummary.model_validate(conversation)


@router.post("/conversations/{conversation_id}/clear", status_code=status.HTTP_204_NO_CONTENT)
def clear_conversation(conversation_id: int, request: Request, current_user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_write", limit=30)
    conversation, _ = _owned_conversation(db, current_user, conversation_id, lock=True)
    db.query(ChatMessage).filter(ChatMessage.conversation_id == conversation.id).delete(synchronize_session=False)
    conversation.title = "New conversation"
    conversation.updated_at = datetime.now(timezone.utc)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: int, request: Request, current_user: User = Depends(get_current_user),
                        db: Session = Depends(get_db)):
    _enforce_chat_limit(db, request, current_user, "chat_write", limit=30)
    conversation, _ = _owned_conversation(db, current_user, conversation_id, lock=True)
    db.delete(conversation)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
