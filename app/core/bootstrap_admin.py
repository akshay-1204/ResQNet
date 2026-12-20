"""One-time setup-token generation and verified local administrator MFA recovery."""
from __future__ import annotations

import argparse
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import (
    create_token,
    purpose_secret_digest,
    encrypt_totp_secret,
    generate_totp_secret,
    totp_provisioning_uri,
)
from app.core.private_files import secure_private_file
from app.database.database import engine
from app.models.models import AdminInitialization, AdminMFACredential, AuthSession, User


def operator_secret_directory() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share"))
    return base / "ResQNet"


def _secure_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt" and path.exists():
        # Recover a prior empty DACL before replacing an existing operator file.
        secure_private_file(path, operator_rights="M")
    path.write_text(content, encoding="utf-8")
    if os.name == "nt":
        # Operator only needs to read the one-time token or enrollment file.
        secure_private_file(path, operator_rights="R")
    else:
        path.chmod(0o600)


def _verify_database(session: Session, expected: str) -> None:
    if engine.url.database != expected:
        raise SystemExit("Configured database name does not match --database")
    if session.execute(text("SELECT current_database()")).scalar_one() != expected:
        raise SystemExit("Connected database does not match --database")


def generate_setup_token(session: Session) -> Path:
    session.execute(text("SELECT pg_advisory_xact_lock(728163442)"))
    existing_admin = session.query(User.id).filter(User.role == "ADMIN").first()
    setup = session.query(AdminInitialization).filter(AdminInitialization.id == 1).with_for_update().first()
    if existing_admin:
        if setup is not None and setup.consumed_at is None:
            setup.consumed_at = datetime.now(timezone.utc)
            session.commit()
        raise SystemExit("An administrator already exists; initialization cannot be reopened")
    if setup is not None and setup.consumed_at is not None:
        raise SystemExit("Administrator initialization is already consumed")
    raw_token = secrets.token_urlsafe(48)
    now = datetime.now(timezone.utc)
    if setup is None:
        setup = AdminInitialization(id=1, token_hash=purpose_secret_digest("admin-initialization", raw_token), expires_at=now + timedelta(hours=24))
        session.add(setup)
    else:
        setup.token_hash = purpose_secret_digest("admin-initialization", raw_token)
        setup.expires_at = now + timedelta(hours=24)
    session.commit()
    path = operator_secret_directory() / "admin-initialization-token.txt"
    _secure_write(path, raw_token + "\n")
    return path


def reset_admin_mfa(session: Session, email: str) -> Path:
    session.execute(text("SELECT pg_advisory_xact_lock(728163442)"))
    user = session.query(User).filter(User.email == email.strip().lower(), User.role == "ADMIN", User.is_active.is_(True)).with_for_update().first()
    if user is None:
        raise SystemExit("No active administrator matched the supplied email")
    credential = session.query(AdminMFACredential).filter(AdminMFACredential.user_id == user.id).with_for_update().first()
    secret = generate_totp_secret()
    if credential is None:
        credential = AdminMFACredential(user_id=user.id, secret_ciphertext=encrypt_totp_secret(secret))
        session.add(credential)
    else:
        credential.secret_ciphertext = encrypt_totp_secret(secret)
        credential.confirmed_at = None
        credential.last_totp_step = None
        credential.recovery_code_digests = []
    session.query(AuthSession).filter(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None)).update(
        {AuthSession.revoked_at: datetime.now(timezone.utc)}, synchronize_session=False
    )
    session.commit()
    enrollment = create_token(
        {"sub": str(user.id), "scope": "admin_mfa_enrollment"},
        token_type="admin_enrollment",
        lifetime=timedelta(minutes=30),
    )
    payload = {
        "enrollment_token": enrollment,
        "totp_secret": secret,
        "otpauth_uri": totp_provisioning_uri(secret, user.email),
    }
    path = operator_secret_directory() / "admin-mfa-recovery.json"
    _secure_write(path, json.dumps(payload, indent=2) + "\n")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="ResQNet one-time administrator setup tools")
    parser.add_argument("--database", required=True, help="Exact configured database name")
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--generate-token", action="store_true", help="Provision a single-use initialization token")
    actions.add_argument("--recover-admin-mfa", metavar="EMAIL", help="Reset MFA for an admin after out-of-band identity verification")
    args = parser.parse_args()
    with Session(engine) as session:
        _verify_database(session, args.database)
        if args.generate_token:
            generate_setup_token(session)
            print("Single-use administrator setup token saved to authorized private storage.")
        else:
            reset_admin_mfa(session, args.recover_admin_mfa)
            print("Administrator authenticator recovery material saved to authorized private storage.")


if __name__ == "__main__":
    main()
