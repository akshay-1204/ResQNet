import os
import requests
from pathlib import Path
import streamlit as st
from components.top_navigation import render_top_navigation
from components.signup import render_signup, render_volunteer_signup, render_organization_signup
from components.dashboards import render_dashboard

st.set_page_config(
    page_title="ResQNet | Disaster Relief",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

API_BASE = os.getenv(
    "RESQNET_API_URL",
    "http://127.0.0.1:8000"
).rstrip("/")


# RESQNET EXTERNAL CSS
style_path = (
    Path(__file__).resolve().parent
    / "styles"
    / "dashboard.css"
)

st.markdown(
    f"<style>{style_path.read_text(encoding='utf-8')}</style>",
    unsafe_allow_html=True,
)

st.markdown("""
<style>
.stApp {
    background: linear-gradient(145deg, #f1f8ff, #ffffff 55%, #fff7ed);
    color: #102047;
}
.block-container {
    padding-top: 1.2rem;
    max-width: 1600px;
}
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #073b78, #112457);
}
.brand {
    background: linear-gradient(90deg, #063d82, #0c65b0);
    border-radius: 16px;
    padding: 18px 25px;
    color: white;
    font-size: 25px;
    font-weight: 800;
    margin-bottom: 14px;
    box-shadow: 0 5px 20px #0b4f9230;
}
.brand span {
    color: #ff912c;
}
.hero {
    position: relative;
    overflow: hidden;
    background: linear-gradient(110deg, #d9efff, #e5f7ff 58%, #ffe2b4);
    border-radius: 22px;
    padding: 47px 42px;
    min-height: 270px;
    border: 1px solid #d5e8fb;
    margin-bottom: 20px;
}
.hero:before {
    content: "🛡";
    position: absolute;
    right: 8%;
    top: -110px;
    font-size: 360px;
    opacity: .075;
}
.hero:after {
    content: "ResQNet";
    position: absolute;
    right: 6%;
    bottom: 15px;
    font-size: 75px;
    font-weight: 900;
    color: #065ba0;
    opacity: .09;
}
.hero h1 {
    color: #092d68;
    font-size: clamp(32px, 4vw, 56px);
    margin: 0 0 12px 0;
    font-weight: 900;
}
.hero p {
    font-size: 19px;
    color: #25486e;
    max-width: 710px;
    line-height: 1.7;
}
.hero strong {
    color: #f97316;
}
.metric {
    padding: 21px;
    min-height: 125px;
    border-radius: 17px;
    border: 1px solid #dce8f4;
    box-shadow: 0 4px 14px #093b7410;
    margin-bottom: 10px;
}
.metric h3 {
    font-size: 16px;
    color: #273d5b;
    margin: 0 0 10px;
}
.metric h2 {
    font-size: 30px;
    color: #08265c;
    margin: 0;
}
.blue { background: #e1f3ff; }
.orange { background: #fff0df; }
.green { background: #e8f8e8; }
.purple { background: #f0eaff; }
.teal { background: #e2f9f8; }
.section {
    padding: 22px;
    background: #ffffff;
    border: 1px solid #dce8f4;
    border-radius: 17px;
    margin: 12px 0;
    box-shadow: 0 4px 16px #093b7410;
}
.section h3 {
    margin-top: 0;
    color: #0a3674;
}
</style>
""", unsafe_allow_html=True)

if "token" not in st.session_state:
    st.session_state.token = None

if "user" not in st.session_state:
    st.session_state.user = None

with st.sidebar:
    st.title("🛡️ ResQNet")
    st.caption("AI-Assisted Disaster Relief Platform")
    st.divider()

    if st.session_state.token is None:
        st.subheader("🔐 Secure Login")

        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input(
                "Password",
                type="password",
            )
            submitted = st.form_submit_button(
                "Login to ResQNet",
                use_container_width=True,
            )

        if submitted:
            try:
                response = requests.post(
                    f"{API_BASE}/users/login",
                    json={
                        "email": email,
                        "password": password,
                    },
                    timeout=15,
                )
                response.raise_for_status()
                token = response.json()["access_token"]

                profile_response = requests.get(
                    f"{API_BASE}/users/me",
                    headers={
                        "Authorization": f"Bearer {token}"
                    },
                    timeout=15,
                )
                profile_response.raise_for_status()

                st.session_state.token = token
                st.session_state.user = profile_response.json()
                st.rerun()

            except (requests.RequestException, KeyError, ValueError):
                st.error(
                    "Login unsuccessful. Check credentials "
                    "and backend connection."
                )
        st.divider()
        render_signup(API_BASE)
        render_volunteer_signup(API_BASE)
        render_organization_signup(API_BASE)

    else:
        user = st.session_state.user or {}
        st.success("Authenticated")
        st.write(user.get("full_name", "ResQNet User"))
        st.caption(user.get("role", ""))

        if st.button("Logout", use_container_width=True):
            st.session_state.token = None
            st.session_state.user = None
            st.rerun()

    st.divider()
    st.caption("Human approval is required before allocation.")

render_top_navigation()

if st.session_state.token is None:
    st.markdown(
        '<div class="brand">🛡️ ResQ<span>Net</span> &nbsp; '
        '| &nbsp; AI-Assisted Disaster Relief & Coordination</div>',
        unsafe_allow_html=True,
    )

    st.markdown("""
    <div class="hero">
    <h1>Faster Relief.<br>Smarter Response.</h1>
    <p>
    <strong>AI-powered disaster relief coordination</strong>
    connecting citizens, shelters, volunteers, resources,
    and human decision-makers in one platform.
    </p>
    <p>🌍 Coordinate &nbsp; • &nbsp;
    🤖 Analyze &nbsp; • &nbsp;
    ✅ Approve &nbsp; • &nbsp;
    🚚 Deliver Relief</p>
    </div>
    """, unsafe_allow_html=True)
    st.info("Log in to access your ResQNet dashboard.")
else:
    render_dashboard(st.session_state.user)
