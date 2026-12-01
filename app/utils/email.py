
import os
import smtplib
import ssl

from pathlib import Path
from email.message import EmailMessage
from email.utils import formataddr
from dotenv import load_dotenv
from jinja2 import Environment, FileSystemLoader, select_autoescape


load_dotenv()


# Locate HTML templates relative to this file.
BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = BASE_DIR / "templates" / "emails"

template_environment = Environment(
    loader=FileSystemLoader(str(TEMPLATE_DIR)),
    autoescape=select_autoescape(["html", "xml"]),
)

WELCOME_MESSAGES = {
    "CITIZEN": (
        "You can submit disaster relief requests "
        "and track their status through ResQNet."
    ),
    "VOLUNTEER": (
        "Welcome to the ResQNet volunteer program. "
        "Your profile must be verified before you "
        "can participate in relief assignments."
    ),
    "SHELTER_MANAGER": (
        "Welcome to ResQNet. You can manage shelter "
        "information according to your permissions."
    ),
    "RELIEF_COORDINATOR": (
        "Welcome to ResQNet. You can review relief "
        "requests and coordinate authorized operations."
    ),
    "ADMIN": (
        "Welcome to ResQNet. Your administrative "
        "permissions determine which operations "
        "you can manage."
    ),
}


def render_welcome_email(
    full_name: str,
    role: str = "CITIZEN",
) -> str:
    """
    Render the appropriate welcome email template
    according to the user's verified database role.
    """

    normalized_role = role.strip().upper()

    role_templates = {
        "CITIZEN": "citizen_welcome.html",
        "VOLUNTEER": "volunteer_welcome.html",
        "RELIEF_COORDINATOR": "coordinator_welcome.html",
    }

    template_name = role_templates.get(
        normalized_role,
        "welcome.html",
    )

    template = template_environment.get_template(
        template_name
    )

    return template.render(
        full_name=full_name,
        role=normalized_role,
        welcome_message=WELCOME_MESSAGES.get(
            normalized_role,
            "Welcome to ResQNet."
        ),
    )


def send_welcome_email(
    recipient_email: str,
    full_name: str,
    role: str = "CITIZEN",
) -> bool:
    """
    Send HTML and plain-text welcome email.

    Returns True on successful SMTP submission.
    Returns False if configuration or delivery fails.

    This does not guarantee inbox delivery.
    """

    smtp_host = os.getenv("SMTP_HOST")
    smtp_port_value = os.getenv("SMTP_PORT", "587")
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    sender_email = os.getenv("SENDER_EMAIL")

    if not all([
        smtp_host,
        smtp_username,
        smtp_password,
        sender_email,
    ]):
        print("Email configuration is incomplete.")
        return False

    try:
        smtp_port = int(smtp_port_value)

        html_content = render_welcome_email(
            full_name=full_name,
            role=role,
        )

        message = EmailMessage()

        message["Subject"] = "Welcome to ResQNet"
        message["From"] = formataddr(
            ("ResQNet Team", sender_email)
        )
        message["To"] = recipient_email

        # Plain-text fallback for email clients.
        message.set_content(
            f"Hello {full_name},\n\n"
            "Welcome to ResQNet!\n\n"
            "Your account has been successfully created.\n"
            f"Account role: {role}\n\n"
            "You can now access the services available "
            "to your account.\n\n"
            "Regards,\n"
            "ResQNet Team"
        )

        # Add the HTML version.
        message.add_alternative(
            html_content,
            subtype="html",
        )

        if smtp_port == 465:
            with smtplib.SMTP_SSL(
                smtp_host,
                smtp_port,
                timeout=20,
                context=ssl.create_default_context(),
            ) as server:
                server.login(smtp_username, smtp_password)
                if server.send_message(message):
                    return False

        else:
            with smtplib.SMTP(
                smtp_host,
                smtp_port,
                timeout=20,
            ) as server:
                server.ehlo()
                server.starttls(
                    context=ssl.create_default_context()
                )
                server.ehlo()
                server.login(smtp_username, smtp_password)
                if server.send_message(message):
                    return False

        print("Welcome email submitted to SMTP server.")
        return True

    except (ValueError, OSError, smtplib.SMTPException) as error:
        print(
            f"Welcome email delivery failed: "
            f"{type(error).__name__}"
        )
        return False



def render_disaster_alert(
    full_name: str,
    notification_title: str,
    notification_message: str,
    request_id: int,
    request_status: str,
) -> str:
    """
    Render a disaster notification as HTML.

    Jinja2 automatically escapes dynamic content.
    This function does not send emails.
    """

    if request_id <= 0:
        raise ValueError("request_id must be positive")

    template = template_environment.get_template(
        "disaster_alert.html"
    )

    return template.render(
        full_name=full_name,
        notification_title=notification_title,
        notification_message=notification_message,
        request_id=request_id,
        request_status=request_status,
    )


def send_disaster_alert_email(
    recipient_email: str,
    full_name: str,
    notification_title: str,
    notification_message: str,
    request_id: int,
    request_status: str,
) -> bool:
    """
    Submit a disaster notification through SMTP.

    Only call after an authorized application event.
    Never use an AI recommendation as proof of approval.

    True means SMTP submission succeeded, not that
    the email reached the recipient's inbox.
    """

    smtp_host = os.getenv("SMTP_HOST")
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    sender_email = os.getenv("SENDER_EMAIL")

    if not all((
        smtp_host,
        smtp_username,
        smtp_password,
        sender_email,
    )):
        return False

    try:
        smtp_port = int(os.getenv("SMTP_PORT", "587"))

        html_content = render_disaster_alert(
            full_name=full_name,
            notification_title=notification_title,
            notification_message=notification_message,
            request_id=request_id,
            request_status=request_status,
        )

        message = EmailMessage()
        message["Subject"] = notification_title
        message["From"] = formataddr(
            ("ResQNet Team", sender_email)
        )
        message["To"] = recipient_email

        message.set_content(
            f"Hello {full_name},\n\n"
            f"{notification_message}\n\n"
            f"Request Reference: {request_id}\n"
            f"Status: {request_status}\n\n"
            "Please check your ResQNet dashboard "
            "for verified updates.\n\n"
            "Regards,\nResQNet Team"
        )

        message.add_alternative(
            html_content,
            subtype="html",
        )

        
        if smtp_port == 465:
            with smtplib.SMTP_SSL(
                smtp_host,
                smtp_port,
                timeout=20,
                context=ssl.create_default_context(),
            ) as server:
                server.login(
                    smtp_username,
                    smtp_password,
                )
                if server.send_message(message):
                    return False

        else:
            with smtplib.SMTP(
                smtp_host,
                smtp_port,
                timeout=20,
            ) as server:
                server.ehlo()
                server.starttls(
                    context=ssl.create_default_context()
                )
                server.ehlo()
                server.login(
                    smtp_username,
                    smtp_password,
                )
                if server.send_message(message):
                    return False


        return True

    except (OSError, ValueError, smtplib.SMTPException):
        return False
