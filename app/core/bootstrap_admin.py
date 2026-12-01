"""Create the first local administrator with explicit database confirmation."""
import argparse
import getpass

from sqlalchemy import text
from sqlalchemy.orm import Session
from app.core.security import hash_password
from app.database.database import engine
from app.models.models import User

def main():
    parser = argparse.ArgumentParser(description="Create the first administrator in a named database")
    parser.add_argument("--database", required=True, help="Exact configured database name")
    parser.add_argument("--name", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument("--phone", required=True)
    args = parser.parse_args()
    if engine.url.database != args.database:
        raise SystemExit("Configured database name does not match --database")
    password = getpass.getpass("New administrator password: ")
    if len(password) < 8 or password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords must match and contain at least eight characters")
    with Session(engine) as db:
        if db.execute(text("SELECT current_database()" )).scalar_one() != args.database:
            raise SystemExit("Connected database does not match --database")
        db.execute(text("SELECT pg_advisory_xact_lock(728163442)"))
        if db.query(User.id).filter(User.role == "ADMIN").first():
            raise SystemExit("Administrator already exists; use the authorized role-management API")
        db.add(User(full_name=args.name, email=args.email, phone=args.phone,
                    hashed_password=hash_password(password), role="ADMIN", is_active=True))
        db.commit()
    print("Initial administrator created.")

if __name__ == "__main__":
    main()
