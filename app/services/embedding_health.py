"""Content-free embedding health command.

Use ``python -m app.services.embedding_health`` for configuration-only status.
Add ``--probe`` to send one synthetic query to the configured provider.
"""
import argparse
import json
import sys

from app.services.embedding_service import provider_health


def main() -> int:
    parser = argparse.ArgumentParser(description="Check ResQNet embedding provider health without exposing secrets")
    parser.add_argument("--probe", action="store_true", help="send one synthetic embedding request (may incur provider usage)")
    args = parser.parse_args()
    try:
        from app.database.database import SessionLocal
        db = SessionLocal()
        try:
            result = provider_health(db, probe=args.probe)
        finally:
            db.close()
    except Exception:
        result = {"status": "DEGRADED", "category": "SETTINGS_UNAVAILABLE",
                  "provider": "UNKNOWN", "model": "UNKNOWN", "dimensions": 2048,
                  "probe_performed": bool(args.probe)}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in {"HEALTHY", "CONFIGURED"} else 2


if __name__ == "__main__":
    sys.exit(main())
