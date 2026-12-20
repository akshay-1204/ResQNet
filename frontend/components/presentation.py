"""Readable, privacy-aware renderers for structured API responses."""
from __future__ import annotations

from typing import Any

import streamlit as st


_PRIVATE_KEYS = {"hashed_password", "password", "access_token", "refresh_token", "token", "secret", "totp_secret", "recovery_codes", "raw_payload", "raw_response", "embedding"}
_INTERNAL_KEYS = {"id", "user_id", "citizen_id", "organization_id", "volunteer_id", "request_id", "disaster_id", "approval_id", "allocation_id", "assignment_id", "reviewer_id", "reviewed_by_id", "actor_user_id"}


def _label(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


def _value(value: Any) -> str:
    if value is None:
        return "Not provided"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        visible = (
            (key, item)
            for key, item in value.items()
            if _visible_field(str(key))
        )
        return "; ".join(f"{_label(str(key))}: {_value(item)}" for key, item in visible) or "No details"
    if isinstance(value, (list, tuple)):
        return ", ".join(_value(item) for item in value) or "None"
    return str(value)


def _private(key: str) -> bool:
    normalized = key.casefold()
    return normalized in _PRIVATE_KEYS or normalized.endswith("_secret") or normalized.endswith("_token") or normalized.endswith("_digest") or normalized in {"embedding", "vector"}


def _visible_field(key: str) -> bool:
    normalized = key.casefold()
    return (
        not _private(normalized)
        and normalized not in _INTERNAL_KEYS
        and (not normalized.endswith("_id") or normalized == "public_reference_id")
    )


def safe_record(record: dict[str, Any]) -> dict[str, str]:
    """Render a response as labeled text, omitting internal IDs and secrets."""
    result: dict[str, str] = {}
    for key, value in record.items():
        if not _visible_field(str(key)):
            continue
        result[_label(str(key))] = _value(value)
    return result


def render_record_table(records: list[dict[str, Any]], *, empty: str = "No records are available.") -> None:
    rows = [safe_record(row) for row in records if isinstance(row, dict)]
    rows = [row for row in rows if row]
    if not rows:
        st.info(empty)
        return
    st.dataframe(rows, hide_index=True, width="stretch")


def render_record_details(record: dict[str, Any], *, title: str | None = None) -> None:
    if title:
        st.subheader(title)
    details = safe_record(record)
    if not details:
        st.info("No additional details are available.")
        return
    for label, value in details.items():
        st.markdown(f"**{label}:** {value}")
