"""Reset one existing administrator password in resqnet_test_db only."""
import argparse
import getpass

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.api.routes.users import login_user
from app.core.security import hash_password
from app.database.database import engine
from app.models.models import User
from app.schemas.user import UserLogin

TEST_DATABASE = "resqnet_test_db"


def reset_password(db: Session, admin_id: int, password: str) -> tuple[int, str]:
    """Reset and verify a single active admin within the caller's transaction."""
    if db.execute(text("SELECT current_database()" )).scalar_one() != TEST_DATABASE:
        raise ValueError("Refusing to modify a database other than resqnet_test_db")
    if len(password) < 8:
        raise ValueError("Password must contain at least eight characters")
    admin = db.query(User).filter(User.id == admin_id).with_for_update().first()
    if admin is None or admin.role.upper() != "ADMIN" or not admin.is_active:
        raise ValueError("Selected account is not an active administrator")
    admin.hashed_password = hash_password(password)
    db.flush()
    # The same code used by the login API verifies the new password; do not print its token.
    login_user(UserLogin(email=admin.email, password=password), db)
    return admin.id, admin.email


def main() -> None:
    parser = argparse.ArgumentParser(description="Reset an existing test-database administrator password")
    parser.add_argument("--admin-id", type=int, required=True, help="ID of the existing active administrator")
    args = parser.parse_args()
    if args.admin_id <= 0:
        parser.error("--admin-id must be positive")
    password = getpass.getpass("New administrator password: ")
    if password != getpass.getpass("Confirm new password: "):
        raise SystemExit("Passwords do not match; nothing changed")
    test_engine = create_engine(engine.url.set(database=TEST_DATABASE))
    try:
        with Session(test_engine) as db:
            try:
                admin_id, email = reset_password(db, args.admin_id, password)
                db.commit()
            except Exception:
                db.rollback()
                raise
        print(f"Updated administrator ID {admin_id} ({email}) in {TEST_DATABASE}; login verified.")
    finally:
        test_engine.dispose()


if __name__ == "__main__":
    main()
