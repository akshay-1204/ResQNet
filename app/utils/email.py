
import os
import smtplib
import ssl
import json
import secrets
import re
from datetime import datetime, timezone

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


def _capture_email_if_configured(message: EmailMessage) -> bool | None:
    """Capture test mail metadata locally; never fall back to SMTP in capture mode.

    The body is intentionally omitted so recovery tokens and OTPs cannot be
    persisted by the acceptance capture transport.
    """
    transport = os.getenv("RESQNET_EMAIL_TRANSPORT", "SMTP").strip().upper()
    if transport == "SMTP":
        return None
    if transport != "CAPTURE":
        return False
    try:
        capture_dir = os.getenv("RESQNET_EMAIL_CAPTURE_DIRECTORY")
        if capture_dir:
            directory = Path(capture_dir).expanduser()
        else:
            # In local CAPTURE mode, default outside the repository to a
            # per-user private directory. Never fall back to SMTP in this mode.
            local_app_data = os.getenv("LOCALAPPDATA")
            if os.name == "nt" and local_app_data:
                directory = Path(local_app_data) / "ResQNet" / "email-capture"
            else:
                directory = Path.home() / ".local" / "share" / "ResQNet" / "email-capture"
        directory.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            from app.services.document_security import _secure_windows_storage_acl
            _secure_windows_storage_acl(directory)
        else:
            directory.chmod(0o700)
        record = {
            "event_id": secrets.token_hex(12),
            "recipient": str(message.get("To", "")),
            "subject": str(message.get("Subject", "")),
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        target = directory / f"{record['event_id']}.json"
        with target.open("x", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False)
        _capture_manual_recovery_token(message, record["event_id"])
        return True
    except (OSError, TypeError, ValueError):
        return False


def _capture_manual_recovery_token(message: EmailMessage, event_id: str) -> None:
    """Store a reset token only in the tracked manual-acceptance private folder.

    Normal CAPTURE metadata stays body-free. The runner explicitly configures
    this opt-in path for a disposable session, never for production deployment.
    """
    token_root_raw = os.getenv("RESQNET_EMAIL_RECOVERY_TOKEN_DIRECTORY")
    if not token_root_raw or str(message.get("Subject", "")) != "ResQNet password recovery":
        return
    try:
        local_raw = Path(os.environ["LOCALAPPDATA"])
        capture_raw = Path(os.environ["RESQNET_EMAIL_CAPTURE_DIRECTORY"])
        token_raw = Path(token_root_raw)
        for candidate in (local_raw, capture_raw, token_raw):
            if candidate.exists():
                info = candidate.lstat()
                if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                    return
        local_data = local_raw.resolve(strict=True)
        capture_directory = capture_raw.resolve(strict=True)
        token_root = token_raw.resolve()
        if local_data.name.casefold() != "operator-local":
            return
        session_root = local_data.parent
        if capture_directory != (session_root / "email-capture").resolve():
            return
        if token_root != (local_data / "ResQNet" / "recovery-tokens").resolve():
            return
        token_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == "nt":
            from app.services.document_security import _secure_windows_storage_acl
            _secure_windows_storage_acl(token_root)
        else:
            token_root.chmod(0o700)
        body = message.get_content()
        match = re.search(
            r"one-time recovery token in the password reset form:\s*([A-Za-z0-9_-]{32,})",
            body,
            re.IGNORECASE,
        )
        if not match:
            return
        record = {
            "event_id": event_id,
            "recipient": str(message.get("To", "")),
            "token": match.group(1),
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        target = token_root / f"{event_id}.json"
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(record, output, ensure_ascii=False)
        if os.name != "nt":
            target.chmod(0o600)
    except (KeyError, OSError, RuntimeError, ValueError, TypeError):
        # Fail closed without sending through live SMTP or writing logs.
        return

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

    Returns True when SMTP accepts the message or CAPTURE records it locally.
    Returns False if configuration, capture or delivery fails. CAPTURE is not
    an email delivery and callers must not label it as SENT.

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

        captured = _capture_email_if_configured(message)
        if captured is not None:
            return captured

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


def send_password_recovery_email(recipient_email: str, token: str) -> bool:
    """Send a short-lived, single-use recovery token through configured SMTP."""
    smtp_host = os.getenv("SMTP_HOST")
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    sender_email = os.getenv("SENDER_EMAIL")
    if not all((smtp_host, smtp_username, smtp_password, sender_email)):
        return False
    try:
        message = EmailMessage()
        message["Subject"] = "ResQNet password recovery"
        message["From"] = formataddr(("ResQNet Support", sender_email))
        message["To"] = recipient_email
        message.set_content(
            "A password recovery was requested for your ResQNet account.\n\n"
            f"Use this one-time recovery token in the password reset form: {token}\n\n"
            "The token expires in 30 minutes. If you did not request this, ignore this email."
        )
        captured = _capture_email_if_configured(message)
        if captured is not None:
            return captured
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20, context=ssl.create_default_context()) as server:
                server.login(smtp_username, smtp_password)
                server.send_message(message)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
                server.ehlo()
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
                server.login(smtp_username, smtp_password)
                server.send_message(message)
        return True
    except (OSError, ValueError, smtplib.SMTPException):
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

    True means SMTP accepted the message or CAPTURE recorded it locally. In
    CAPTURE mode this is not an email delivery. SMTP acceptance does not prove
    that the email reached the recipient's inbox.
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

        captured = _capture_email_if_configured(message)
        if captured is not None:
            return captured

        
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
