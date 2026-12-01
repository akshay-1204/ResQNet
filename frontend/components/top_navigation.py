"""Navigation mirrors backend roles; FastAPI remains the source of enforcement."""

from pathlib import Path

import streamlit as st


def render_top_navigation() -> None:
    style_path = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
    if style_path.exists():
        st.markdown(f"<style>{style_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
    if not st.session_state.get("token"):
        return
    role = str((st.session_state.get("user") or {}).get("role", "")).upper()
    staff = role in {"ADMIN", "RELIEF_COORDINATOR"}
    links = [("Home", "app.py")]
    if role in {"CITIZEN", "ADMIN", "RELIEF_COORDINATOR"}:
        links.append(("Disasters", "pages/08_Disaster_Relief_Map.py"))
    if role == "CITIZEN":
        links.extend([("My Requests", "pages/01_Relief_Requests.py"), ("Shelters", "pages/02_Shelter_Management.py")])
    elif role == "VOLUNTEER":
        links.append(("Volunteer Profile", "pages/03_Volunteer_Management.py"))
    elif role == "SHELTER_MANAGER":
        links.append(("Shelters", "pages/02_Shelter_Management.py"))
    elif staff:
        links.extend([
            ("Requests", "pages/01_Relief_Requests.py"), ("Shelters", "pages/02_Shelter_Management.py"),
            ("Volunteers", "pages/03_Volunteer_Management.py"), ("Resources", "pages/04_Resource_Management.py"),
            ("Allocations", "pages/07_Allocation_Tracking.py"), ("Approvals", "pages/06_Human_Approvals.py"),
            ("AI Supervisor", "pages/05_AI_Supervisor.py"),
            ("Documents & RAG", "pages/10_Documents_RAG.py"),
        ])
    if role == "ADMIN":
        links.insert(1, ("Administration", "pages/09_Admin_Management.py"))
    st.markdown("#### ResQNet Navigation")
    for column, (label, target) in zip(st.columns(min(5, len(links))), links[:5]):
        with column:
            st.page_link(target, label=label, use_container_width=True)
    if len(links) > 5:
        with st.popover("More"):
            for label, target in links[5:]:
                st.page_link(target, label=label)
    st.divider()
