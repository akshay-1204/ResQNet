import requests
import streamlit as st


def _safe_validation_message(response: requests.Response) -> str:
    """Summarize allowlisted validation fields without echoing submitted values."""
    labels = {
        "email": "email address",
        "full_name": "full name",
        "phone": "phone number",
        "password": "password",
        "skills": "skills",
        "training_details": "training and certifications",
        "operational_areas": "operational areas",
        "organization_name": "organization name",
        "organization_address": "organization address",
        "registration_number": "registration number",
    }
    try:
        details = response.json().get("detail", [])
    except (ValueError, AttributeError):
        details = []
    fields = set()
    if isinstance(details, list):
        for item in details:
            if not isinstance(item, dict):
                continue
            location = item.get("loc", [])
            field = location[-1] if isinstance(location, (list, tuple)) and location else None
            if field in labels:
                fields.add(field)
    if fields == {"email"}:
        return "Enter a valid email address using a supported domain (for example, example.com)."
    if fields:
        safe_labels = ", ".join(labels[field] for field in sorted(fields))
        return f"Please review these fields: {safe_labels}. No account was created."
    return "Some registration details did not pass validation. Review the form and try again. No account was created."


def render_signup(api_base: str, *, on_success=None):
    with st.expander("Create a Citizen Account", expanded=False):
        with st.form("citizen_signup_form"):
            full_name = st.text_input(
                "Full Name",
                key="signup_name",
            )
            email = st.text_input(
                "Email Address",
                key="signup_email",
            )
            phone = st.text_input(
                "Phone Number",
                key="signup_phone",
            )
            password = st.text_input(
                "Password",
                type="password",
                key="signup_password",
            )
            confirm = st.text_input(
                "Confirm Password",
                type="password",
                key="signup_confirm",
            )

            submitted = st.form_submit_button(
                "Sign Up",
                width="stretch",
            )

        if not submitted:
            return

        if len(full_name.strip()) < 2:
            st.error("Enter your full name.")
            return

        if len(password) < 8:
            st.error("Password must be at least 8 characters.")
            return

        if password != confirm:
            st.error("Passwords do not match.")
            return

        if not 7 <= len(phone.strip()) <= 20:
            st.error("Enter a valid phone number.")
            return

        try:
            response = requests.post(
                f"{api_base}/users/",
                json={
                    "full_name": full_name.strip(),
                    "email": email.strip(),
                    "phone": phone.strip(),
                    "password": password,
                },
                timeout=15,
            )

            if response.status_code == 201:
                user = response.json()

                if user.get("role") != "CITIZEN":
                    st.error("Unexpected registration role.")
                    return

                if on_success:
                    on_success(email.strip())
                else:
                    st.success("Account created successfully. Please sign in.")

            elif response.status_code == 409:
                st.error(
                    "An account with this email or phone "
                    "already exists."
                )

            elif response.status_code == 422:
                st.error(_safe_validation_message(response))

            else:
                st.error(
                    f"Registration unsuccessful "
                    f"(HTTP {response.status_code})."
                )

        except requests.RequestException:
            st.error(
                "Cannot reach the ResQNet backend. "
                "Start FastAPI before registering."
            )


def render_volunteer_signup(api_base: str, *, on_success=None):
    with st.expander("Become a Volunteer", expanded=False):
        st.caption("Your application requires administrator verification before operational assignment.")
        with st.form("volunteer_signup_form"):
            name = st.text_input("Full name")
            email = st.text_input("Email address")
            phone = st.text_input("Phone number")
            password = st.text_input("Password", type="password", key="volunteer_signup_password")
            confirm = st.text_input("Confirm password", type="password", key="volunteer_signup_confirm")
            skills = st.multiselect("Skills", ["First Aid", "Medical Support", "Search and Rescue", "Food Distribution", "Shelter Support", "Transportation", "Communication", "Other"])
            training = st.text_area("Training and certifications")
            submitted = st.form_submit_button("Submit volunteer application")
        if submitted:
            if len(name.strip()) < 2 or len(password) < 8 or password != confirm or not 7 <= len(phone.strip()) <= 20:
                st.error("Enter valid details and matching passwords of at least eight characters.")
                return
            try:
                response = requests.post(f"{api_base}/users/register-volunteer", json={
                    "full_name": name.strip(), "email": email.strip(), "phone": phone.strip(),
                    "password": password, "skills": skills, "training_details": training.strip() or None,
                }, timeout=15)
                if response.status_code == 201:
                    if on_success:
                        on_success(email.strip())
                    else:
                        st.success("Account created successfully. Please sign in.")
                elif response.status_code == 409:
                    st.error("An account with this email or phone already exists.")
                elif response.status_code == 422:
                    st.error(_safe_validation_message(response))
                else:
                    st.error(f"Could not submit application (HTTP {response.status_code}). Check your details.")
            except requests.RequestException:
                st.error("Cannot reach the ResQNet backend.")


def render_organization_signup(api_base: str, *, on_success=None):
    with st.expander("Register Organization / NGO", expanded=False):
        st.caption("Applications remain pending until an administrator verifies the organization.")
        with st.form("organization_signup_form"):
            name = st.text_input("Applicant full name")
            email = st.text_input("Applicant email")
            phone = st.text_input("Contact phone")
            password = st.text_input("Password", type="password", key="ngo_signup_password")
            confirm = st.text_input("Confirm password", type="password", key="ngo_signup_confirm")
            organization = st.text_input("Organization name")
            address = st.text_area("Organization address")
            registration = st.text_input("Registration number (optional)")
            submitted = st.form_submit_button("Submit organization application")
        if submitted:
            if len(name.strip()) < 2 or len(organization.strip()) < 2 or len(address.strip()) < 2 or len(password) < 8 or password != confirm or not 7 <= len(phone.strip()) <= 20:
                st.error("Enter valid details and matching passwords of at least eight characters.")
                return
            try:
                response = requests.post(f"{api_base}/users/register-ngo", json={
                    "full_name": name.strip(), "email": email.strip(), "phone": phone.strip(),
                    "password": password, "organization_name": organization.strip(),
                    "organization_address": address.strip(), "registration_number": registration.strip() or None,
                }, timeout=15)
                if response.status_code == 201:
                    if on_success:
                        on_success(email.strip())
                    else:
                        st.success("Account created successfully. Please sign in.")
                elif response.status_code == 409:
                    st.error("Account or organization registration already exists.")
                elif response.status_code == 422:
                    st.error(_safe_validation_message(response))
                else:
                    st.error(f"Could not submit application (HTTP {response.status_code}). Check your details.")
            except requests.RequestException:
                st.error("Cannot reach the ResQNet backend.")
