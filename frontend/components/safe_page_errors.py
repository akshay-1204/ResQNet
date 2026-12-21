"""Safe boundary for Streamlit page-render failures."""
from __future__ import annotations

import logging
from uuid import uuid4

import streamlit as st


_LOGGER = logging.getLogger("resqnet.frontend")


def run_navigation_safely(navigation) -> None:
    """Hide internal render exceptions while logging only a safe correlation ID."""
    try:
        navigation.run()
    except Exception:
        reference = uuid4().hex[:12]
        _LOGGER.error("frontend_page_render_failed category=UI_RENDER_FAILURE reference=%s", reference)
        st.error(
            "This page is temporarily unavailable. If you submitted an action, verify its status before retrying. "
            f"Reference: {reference}"
        )
