from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.models.models import Notification
from app.utils.email import send_disaster_alert_email
from test_relief_status_protection import status_context


def test_failed_email_can_be_retried_without_resending_success(status_context, monkeypatch):
    # The endpoint's delivery function is replaced below, so this test checks
    # SMTP status transitions rather than the global CI capture transport.
    monkeypatch.setenv("RESQNET_EMAIL_TRANSPORT", "SMTP")
    db = status_context["db"]
    coordinator = status_context["coordinator"]
    coordinator.role = "RELIEF_COORDINATOR"
    db.flush()
    notification = Notification(
        user_id=status_context["citizen"].id, request_id=status_context["request_id"],
        event_key=f"dispatch-test-{uuid4().hex}", notification_type="REQUEST_RECEIVED",
        title="Request received", message="Your request was recorded.", email_status="PENDING",
    )
    db.add(notification)
    db.flush()
    calls = []

    def mocked_send(**kwargs):
        calls.append(kwargs)
        return len(calls) > 1

    monkeypatch.setattr("app.api.routes.notifications.send_disaster_alert_email", mocked_send)
    with TestClient(app) as client:
        path = f"/notifications/{notification.id}/email/dispatch"
        assert client.post(path).status_code == 403
        coordinator.role = "ADMIN"
        db.flush()
        failed = client.post(path)
        assert failed.status_code == 200, failed.text
        assert failed.json()["email_status"] == "FAILED"
        assert client.post(path).status_code == 409
        sent = client.post(path + "?retry_failed=true")
        assert sent.status_code == 200, sent.text
        assert sent.json()["email_status"] == "SENT"
        assert sent.json()["sent_at"] is not None
        assert client.post(path + "?retry_failed=true").json()["email_status"] == "SENT"
    assert len(calls) == 2
    assert calls[0]["recipient_email"] == status_context["citizen"].email


def test_smtp_refused_recipient_is_not_reported_as_sent(monkeypatch):
    # CI captures notifications by default; this test explicitly exercises the
    # SMTP refusal path with its mocked SMTP transport.
    monkeypatch.setenv("RESQNET_EMAIL_TRANSPORT", "SMTP")
    for key, value in {"SMTP_HOST": "smtp.test", "SMTP_PORT": "587", "SMTP_USERNAME": "test",
                       "SMTP_PASSWORD": "test", "SENDER_EMAIL": "sender@example.com"}.items():
        monkeypatch.setenv(key, value)

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def ehlo(self):
            pass
        def starttls(self, **kwargs):
            pass
        def login(self, *args):
            pass
        def send_message(self, message):
            return {"recipient@example.com": (550, b"rejected")}

    monkeypatch.setattr("app.utils.email.smtplib.SMTP", FakeSMTP)
    assert not send_disaster_alert_email(
        "recipient@example.com", "Recipient", "Test", "Test message", 1, "PENDING"
    )
