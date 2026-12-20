"""Administrator-only account and organization management page."""
from pathlib import Path

import streamlit as st

from components.admin_management import render_admin_management
from components.top_navigation import render_top_navigation
from components.page_access import require_page_user

st.set_page_config(page_title="Account and Organization Management | ResQNet", page_icon="🛡️", layout="wide")
style = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if style.exists():
    st.markdown(f"<style>{style.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
require_page_user({"ADMIN"}, portal_hint="Administrator")
render_top_navigation()
render_admin_management()
