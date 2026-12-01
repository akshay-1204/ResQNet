from pathlib import Path
import streamlit as st
from components.top_navigation import render_top_navigation
from components.admin_management import render_admin_management

st.set_page_config(
    page_title="Admin Management | ResQNet",
    page_icon="??",
    layout="wide",
)

css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists():
    st.markdown(
        f"<style>{css.read_text(encoding='utf-8')}</style>",
        unsafe_allow_html=True,
    )

render_top_navigation()

user = st.session_state.get("user") or {}
role = str(user.get("role", "")).upper()

if not st.session_state.get("token") or role != "ADMIN":
    st.error("Administrator access required.")
    st.stop()

render_admin_management()
st.stop()

st.markdown("""
<div style="
background:linear-gradient(110deg,#073b78,#0891b2);
padding:28px;
border-radius:18px;
border-left:7px solid #fb923c;
">
<h1 style="color:white;margin:0">?? ResQNet Administration</h1>
<p style="color:#e0f2fe">
Platform oversight, disaster operations, and access governance.
</p>
</div>
""", unsafe_allow_html=True)

st.write("")

a, b, c, d = st.columns(4)
a.metric("Registered Users", "?")
b.metric("Active Disasters", "?")
c.metric("Relief Coordinators", "?")
d.metric("Platform Alerts", "?")

users, disasters, monitoring, security = st.tabs([
    "?? User Management",
    "?? Disaster Management",
    "?? System Monitoring",
    "?? Security & Audit",
])

with users:
    st.subheader("User Accounts")

    search = st.text_input(
        "Search users",
        placeholder="Name or email",
    )

    st.dataframe({
        "User ID": [],
        "Name": [],
        "Email": [],
        "Role": [],
        "Status": [],
    }, hide_index=True, use_container_width=True)

    st.info(
        "User records will be displayed after checking "
        "the admin API and its permissions."
    )

    with st.form("admin_user_management_preview"):
        st.selectbox(
            "Assign Role",
            ["CITIZEN", "RELIEF_COORDINATOR", "ADMIN"],
            disabled=True,
        )
        st.number_input(
            "User ID",
            min_value=1,
            disabled=True,
        )
        st.form_submit_button(
            "Update User",
            disabled=True,
            use_container_width=True,
        )

with disasters:
    st.subheader("Disaster Operations")

    st.dataframe({
        "Disaster ID": [],
        "Disaster": [],
        "Location": [],
        "Severity": [],
        "Status": [],
    }, hide_index=True, use_container_width=True)

    st.info(
        "Verified disaster records will appear here."
    )

    with st.form("admin_disaster_preview"):
        st.text_input("Disaster Name", disabled=True)
        st.text_input("Affected Location", disabled=True)
        st.text_area("Description", disabled=True)

        st.form_submit_button(
            "Save Disaster",
            disabled=True,
            use_container_width=True,
        )

with monitoring:
    st.subheader("Backend & AI Monitoring")

    for name in [
        "FastAPI Backend",
        "PostgreSQL Database",
        "JWT Authentication",
        "LangGraph Supervisor",
        "AI Agent Services",
        "Human Approval Workflow",
    ]:
        st.markdown(f"**{name}**")
        st.caption("Health check not yet connected.")

    st.warning(
        "A component is not considered healthy until "
        "its status is verified by an appropriate check."
    )

with security:
    st.subheader("Access Control & Audit")

    st.success(
        "Public registration is intended for citizen accounts."
    )

    st.info(
        "Administrative operations require backend RBAC. "
        "Frontend role checks alone are insufficient."
    )

    st.warning(
        "Approvals and resource allocations must retain "
        "their existing authorized human-review safeguards."
    )

    st.subheader("Audit History")

    st.dataframe({
        "Timestamp": [],
        "Actor": [],
        "Action": [],
        "Result": [],
    }, hide_index=True, use_container_width=True)

    st.caption(
        "Audit history will only be shown if supported "
        "by verified backend records."
    )

st.divider()
st.caption("ResQNet | Administrative Operations")
