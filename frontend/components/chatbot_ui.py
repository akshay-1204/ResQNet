"""Role-scoped, persistent chatbot UI backed by the shared ResQNet chat API."""
from __future__ import annotations

import re
from uuid import uuid4

import streamlit as st

from services.api_client import get_collection, request_api


ROLE_LABELS = {"CITIZEN": "AI Safety Assistant", "VOLUNTEER": "AI Field Assistant", "NGO": "AI NGO Assistant", "ADMIN": "AI Copilot"}
SUGGESTIONS = {
    "CITIZEN": ["What should I include in a relief request?", "How do I confirm an incident location?", "Where can I find emergency instructions?"],
    "VOLUNTEER": ["How do I respond to an assignment?", "What should I report during field work?", "How do I verify a delivery?"],
    "NGO": ["How can our organization offer resources?", "How are inventory offers reviewed?", "What does our offer status mean?"],
    "ADMIN": ["Summarize current operational guidance.", "Which policy sources apply to this disaster?", "Explain the review steps before dispatch."],
}

_INTERNAL_RESPONSE_MARKERS = re.compile(
    r"\b(?:operational_facts|policy_evidence|raw_workflow_state)\b",
    re.IGNORECASE,
)


def _safe_assistant_content(content: object) -> str:
    """Hide persisted legacy debug responses without changing conversation data."""
    text = content if isinstance(content, str) else ""
    if _INTERNAL_RESPONSE_MARKERS.search(text):
        return (
            "I couldn't verify an answer from current authorized records or "
            "applicable policy evidence. Please try again or ask an authorized operator."
        )
    return text


def _operational_table_rows(role: str, facts: list[dict]) -> list[dict[str, object]]:
    """Format only role-approved operational fields; never dump raw tool JSON."""
    rows: list[dict[str, object]] = []
    for fact in facts:
        if role == "CITIZEN" and fact.get("reference"):
            rows.append({"Request": fact.get("reference"), "Status": fact.get("status"),
                         "Priority": fact.get("priority"), "Zone": fact.get("zone"),
                         "Categories": ", ".join(map(str, fact.get("assistance_categories") or [])),
                         "Submitted": fact.get("submitted_at")})
        elif role == "VOLUNTEER" and fact.get("assignment_reference"):
            rows.append({"Assignment": fact.get("assignment_reference"), "Status": fact.get("status"),
                         "Request": fact.get("request_reference"), "Disaster": fact.get("disaster_reference"),
                         "Categories": ", ".join(map(str, fact.get("assistance_categories") or []))})
        elif role == "VOLUNTEER" and ("overall_availability" in fact or "availability_status" in fact):
            rows.append({"Disaster": fact.get("disaster_reference", "Overall"),
                         "Disaster status": fact.get("disaster_status"),
                         "Availability": fact.get("availability_status", fact.get("overall_availability")),
                         "Skills": ", ".join(map(str, fact.get("skills") or [])),
                         "Capacity": fact.get("capacity"),
                         "From": fact.get("available_from"), "Until": fact.get("available_until")})
        elif role == "NGO" and "organization_reference" in fact:
            rows.append({"Organization": fact.get("organization_reference"),
                         "Approval": fact.get("organization_status"),
                         "Identity review": fact.get("identity_review_status"),
                         "Registration review": fact.get("registration_review_status"),
                         "Operational eligibility": fact.get("operational_eligibility"),
                         "Missing prerequisites": ", ".join(map(str, fact.get("missing_prerequisites") or []))})
        elif role == "NGO" and fact.get("availability"):
            rows.append({"Record": "Organization eligibility", "Status": "Not operationally eligible",
                         "Details": fact.get("availability")})
        elif role == "NGO" and fact.get("resource"):
            rows.append({"Record": "Inventory", "Resource": fact.get("resource"),
                         "Category": fact.get("category"), "Unit": fact.get("unit"),
                         "Available": fact.get("available"), "Reserved": fact.get("reserved"),
                         "Dispatched": fact.get("dispatched"), "Damaged": fact.get("damaged")})
        elif role == "NGO" and fact.get("type"):
            rows.append({"Record": "Vehicle", "Type": fact.get("type"),
                         "Availability": fact.get("status"), "Operations": fact.get("operational_status"),
                         "Verified": fact.get("verification_status")})
        elif role == "NGO" and fact.get("assignment_reference"):
            rows.append({"Record": "Assignment", "Assignment": fact.get("assignment_reference"),
                         "Status": fact.get("status"), "Request": fact.get("request_reference"),
                         "Categories": ", ".join(map(str, fact.get("categories") or []))})
        elif role == "NGO" and fact.get("offer_type"):
            rows.append({"Record": "Support offer", "Disaster": fact.get("disaster_reference"),
                         "Type": fact.get("offer_type"), "Category": fact.get("category"),
                         "Quantity": fact.get("quantity"), "Unit": fact.get("unit"),
                         "Status": fact.get("status"), "From": fact.get("available_from"),
                         "Until": fact.get("available_until")})
        elif role == "ADMIN" and fact.get("responder_type"):
            rows.append({"Responder": fact.get("responder_type"), "Reference": fact.get("reference"),
                         "Approval": fact.get("approval_status"), "Identity": fact.get("identity_status"),
                         "Registration": fact.get("registration_status"),
                         "Readiness": fact.get("readiness_status"),
                         "Availability": fact.get("availability_status"),
                         "Eligibility": fact.get("operational_eligibility"),
                         "Missing prerequisites": ", ".join(map(str, fact.get("missing_prerequisites") or []))})
        elif role == "ADMIN" and fact.get("request_reference"):
            shortages = fact.get("latest_shortages") or []
            shortage_summary = "; ".join(
                f"{item.get('category') or item.get('resource_name')}: "
                f"{item.get('requested_quantity', 'unknown')} required, "
                f"{item.get('available_quantity', 'unknown')} available, "
                f"{item.get('shortage_quantity', 'unknown')} shortage {item.get('unit') or ''}".strip()
                for item in shortages if isinstance(item, dict)
            )
            current_match = fact.get("current_resource_match") if isinstance(fact.get("current_resource_match"), dict) else {}
            current_shortages = current_match.get("shortages") or []
            current_summary = "; ".join(
                f"{item.get('category') or item.get('resource_name')}: "
                f"{item.get('requested_quantity', 'unknown')} required, "
                f"{item.get('available_quantity', 'unknown')} eligible available, "
                f"{item.get('shortage_quantity', 'unknown')} shortage {item.get('unit') or '(unit not recorded)'}"
                for item in current_shortages if isinstance(item, dict)
            )
            rows.append({"Request": fact.get("request_reference"), "Status": fact.get("request_status"),
                         "Priority": fact.get("priority"), "Zone": fact.get("zone"),
                         "Location uncertain": fact.get("location_uncertain"),
                         "Categories": ", ".join(map(str, fact.get("assistance_categories") or [])),
                         "Requirements": ", ".join(f"{k}: {v}" for k, v in (fact.get("resource_requirements") or {}).items()),
                         "Current eligible resource match": current_summary or current_match.get("status", "Not available"),
                         "Match checked at": current_match.get("checked_at"),
                         "Saved Supervisor shortage snapshot": shortage_summary or "No saved Supervisor shortage snapshot"})
        elif role == "ADMIN" and fact.get("snapshot_at"):
            rows.append({"Snapshot": fact.get("snapshot_at"), "Active disasters": fact.get("active_disasters"),
                         "Pending approvals": fact.get("pending_human_approvals"),
                         "Available inventory units": fact.get("inventory_available_units"),
                         "Reserved inventory units": fact.get("inventory_reserved_units"),
                         "Available shelter capacity": fact.get("active_shelter_capacity"),
                         "Operational vehicles": fact.get("available_operational_vehicles"),
                         "Available verified volunteers": fact.get("verified_available_volunteer_profiles")})
    return rows


def render_chatbot(role: str, user: dict) -> None:
    role = role.upper()
    st.title(ROLE_LABELS.get(role, "ResQNet Assistant"))
    st.caption("This assistant uses only information authorized for your account. Operational actions require the existing ResQNet workflow and human approval.")
    language = st.selectbox("Response language", ["auto", "en", "te", "hi"], format_func=lambda x: {"auto": "Automatic", "en": "English", "te": "తెలుగు", "hi": "हिन्दी"}[x], key=f"chat_language_{role}")
    permissions, permission_error = request_api("GET", "/chat/permissions")
    if permission_error:
        st.warning(permission_error)
        return
    scope = f"{user.get('id')}:{role}"
    if st.session_state.get("chat_scope") != scope:
        for key in ("chat_conversation_id", "chat_messages", "chat_scope"):
            st.session_state.pop(key, None)
        st.session_state["chat_scope"] = scope
    conversations, error = get_collection("/chat/conversations")
    if error:
        st.warning(error)
        return
    with st.sidebar:
        st.subheader("Conversations")
        if st.button("＋ New conversation", key="chat_new"):
            created, create_error = request_api("POST", "/chat/conversations", payload={"language": "auto"})
            if create_error:
                st.error(create_error)
            else:
                st.session_state["chat_conversation_id"] = created["id"]
                st.rerun()
        for conversation in conversations or []:
            label = conversation.get("title") or "Conversation"
            if st.button(label[:38], key=f"chat_open_{conversation['id']}", width="stretch"):
                st.session_state["chat_conversation_id"] = conversation["id"]
                st.rerun()
        if st.session_state.get("chat_conversation_id"):
            if st.button("Delete selected conversation", key="chat_delete"):
                _, delete_error = request_api("DELETE", f"/chat/conversations/{st.session_state['chat_conversation_id']}")
                if delete_error:
                    st.error(delete_error)
                else:
                    st.session_state.pop("chat_conversation_id", None)
                    st.rerun()
    conversation_id = st.session_state.get("chat_conversation_id")
    if not conversation_id and conversations:
        conversation_id = conversations[0]["id"]
        st.session_state["chat_conversation_id"] = conversation_id
    if not conversation_id:
        st.info("Start a conversation to ask for guidance.")
        return
    history, history_error = request_api("GET", f"/chat/conversations/{conversation_id}")
    if history_error:
        st.warning(history_error)
        return
    messages = history.get("messages", [])
    for message in messages:
        with st.chat_message("user" if message.get("sender_type") == "USER" else "assistant"):
            status = message.get("response_status")
            content = message.get("content") or ""
            if message.get("sender_type") == "USER":
                st.markdown(content)
            elif status in {"PROCESSING", "ACCEPTED"}:
                st.markdown("Checking authorized information…")
                st.caption("This response is still being prepared.")
                if st.button("Refresh response status", key=f"chat_refresh_{message.get('id', message.get('turn_id'))}"):
                    st.rerun()
            elif status == "FAILED":
                st.markdown(_safe_assistant_content(content) or "The answer could not be completed.")
                turn_id = message.get("turn_id")
                if message.get("sender_type") == "ASSISTANT" and turn_id and st.button("Retry this turn", key=f"chat_retry_{turn_id}"):
                    with st.spinner("Retrying the same message…"):
                        _, retry_error = request_api("POST", f"/chat/conversations/{conversation_id}/messages/{turn_id}/retry", timeout=45)
                    if retry_error:
                        st.error(retry_error)
                    else:
                        st.rerun()
            elif message.get("sender_type") == "ASSISTANT":
                st.markdown(_safe_assistant_content(content))
            metadata = message.get("source_metadata") or {}
            citations = metadata.get("citations", [])
            if citations:
                with st.expander("Sources and citations"):
                    for cite in citations:
                        title = cite.get("document_title") or cite.get("document_name") or "ResQNet policy document"
                        locator = cite.get("source_locator") or (f"page:{cite['page_number']}" if cite.get("page_number") else "Source locator unavailable")
                        st.markdown(f"**{title}** · {locator}")
                        if cite.get("source_classification") == "INTERNAL_DRAFT_QA_NOT_OFFICIAL":
                            st.warning("Internal draft / synthetic QA content — not approved official disaster guidance.")
                        else:
                            st.caption("Retrieved ResQNet document. Follow current official emergency directions.")
                        st.caption(cite.get("excerpt") or cite.get("quote") or "")
            operational_facts = metadata.get("operational_facts", [])
            formatted_facts = _operational_table_rows(role, operational_facts if isinstance(operational_facts, list) else [])
            if formatted_facts:
                with st.expander("Verified account information"):
                    st.dataframe(formatted_facts, hide_index=True, width="stretch")
            if metadata.get("limitations"):
                for note in metadata["limitations"]:
                    st.caption(note)
    if not messages:
        st.caption("Try a question")
        suggestion_columns = st.columns(min(3, len(SUGGESTIONS.get(role, []))))
        for column, suggestion in zip(suggestion_columns, SUGGESTIONS.get(role, [])):
            with column:
                if st.button(suggestion, key=f"chat_suggest_{role}_{suggestion}"):
                    st.session_state["chat_pending_prompt"] = suggestion
                    st.rerun()
    prompt = st.chat_input("Ask a question", max_chars=4000)
    prompt = prompt or st.session_state.pop("chat_pending_prompt", None)
    if prompt:
        fingerprint = f"{conversation_id}:{prompt}"
        if st.session_state.get("chat_turn_fingerprint") != fingerprint:
            st.session_state["chat_turn_fingerprint"] = fingerprint
            st.session_state["chat_turn_id"] = str(uuid4())
        with st.spinner("Checking authorized ResQNet information…"):
            result, send_error = request_api(
                "POST", f"/chat/conversations/{conversation_id}/messages",
                payload={"turn_id": st.session_state["chat_turn_id"], "content": prompt, "language": language}, timeout=45,
            )
        if send_error:
            st.error(send_error)
        else:
            st.session_state.pop("chat_turn_id", None)
            st.session_state.pop("chat_turn_fingerprint", None)
            st.rerun()
