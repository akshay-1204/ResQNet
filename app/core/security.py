"""Authentication primitives shared by the API and operator tools."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from jose import jwt
from passlib.context import CryptContext

load_dotenv()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
SECRET_KEY = os.getenv("JWT_SECRET_KEY")
ALGORITHM = os.getenv("ALGORITHM", "HS256")
APP_HMAC_KEY = os.getenv("APP_HMAC_KEY", "").strip() or None
MFA_ENCRYPTION_KEY = os.getenv("MFA_ENCRYPTION_KEY", "").strip() or None
MFA_ENCRYPTION_LEGACY_KEY = os.getenv("MFA_ENCRYPTION_LEGACY_KEY", "").strip() or None
RECOVERY_CODE_HMAC_KEY = os.getenv("RECOVERY_CODE_HMAC_KEY", "").strip() or None
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))
JWT_ISSUER = "resqnet"

if not SECRET_KEY:
    raise ValueError("JWT_SECRET_KEY is missing from .env")
if ALGORITHM not in {"HS256", "HS384", "HS512"}:
    raise ValueError("ALGORITHM must be an approved HMAC JWT algorithm")
if ACCESS_TOKEN_EXPIRE_MINUTES < 1 or REFRESH_TOKEN_EXPIRE_DAYS < 1:
    raise ValueError("JWT token lifetimes must be positive")
if MFA_ENCRYPTION_KEY:
    try:
        Fernet(MFA_ENCRYPTION_KEY.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise ValueError("MFA_ENCRYPTION_KEY must be a valid URL-safe Fernet key") from None
for _setting_name, _setting_value in (
    ("APP_HMAC_KEY", APP_HMAC_KEY),
    ("MFA_ENCRYPTION_LEGACY_KEY", MFA_ENCRYPTION_LEGACY_KEY),
    ("RECOVERY_CODE_HMAC_KEY", RECOVERY_CODE_HMAC_KEY),
):
    if _setting_value and len(_setting_value.encode("utf-8")) < 32:
        raise ValueError(f"{_setting_name} must contain at least 32 UTF-8 bytes")

_DUMMY_PASSWORD_HASH = pwd_context.hash("resqnet-dummy-password-not-a-user")

_PURPOSE_TAGS = {
    "generic": "generic",
    "auth-session": "sess",
    "admin-initialization": "admin-init",
    "password-recovery": "pwd-recovery",
    "mobile-phone": "mobile-phone",
    "mobile-otp": "mobile-otp",
    "delivery-otp": "delivery-otp",
    "identity-provider-subject": "id-subject",
    "identity-webhook-event": "wh-event",
    "identity-card-jti": "card-jti",
}


def hash_password(password: str) -> str:
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 UTF-8 bytes")
    return pwd_context.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    if len(password.encode("utf-8")) > 72:
        return False
    try:
        return pwd_context.verify(password, hashed_password)
    except (ValueError, TypeError):
        return False


def burn_password_check(password: str) -> None:
    """Do a bcrypt check for unknown accounts to reduce timing enumeration."""
    verify_password(password[:72], _DUMMY_PASSWORD_HASH)


def create_token(payload: dict, *, token_type: str, lifetime: timedelta) -> str:
    now = datetime.now(timezone.utc)
    claims = payload.copy()
    claims.update({
        "iss": JWT_ISSUER,
        "iat": now,
        "nbf": now,
        "exp": now + lifetime,
        "token_type": token_type,
    })
    claims.setdefault("jti", secrets.token_urlsafe(18))
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM)


def create_access_token(payload: dict) -> str:
    """Compatibility helper for existing in-process workflow tests."""
    claims = payload.copy()
    claims.setdefault("exp", datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"verify_iss": False})
    if claims.get("iss") not in (None, JWT_ISSUER):
        raise ValueError("Unexpected token issuer")
    return claims


def digest_secret(value: str) -> str:
    """Compatibility wrapper for old unscoped digest callers; prefer a named purpose."""
    return purpose_secret_digest("generic", value)


def digest_secret_candidates(value: str) -> list[str]:
    """Compatibility wrapper for old unscoped digest callers."""
    return purpose_secret_candidates("generic", value)


def verify_secret_digest(value: str, stored_digest: str) -> bool:
    """Compatibility wrapper for old unscoped digest callers."""
    return verify_purpose_secret_digest("generic", value, stored_digest)


def _purpose_secret_v2(purpose: str, value: str) -> str:
    tag = _PURPOSE_TAGS.get(purpose)
    if tag is None:
        raise ValueError("Invalid digest purpose")
    if not APP_HMAC_KEY:
        raise RuntimeError("APP_HMAC_KEY is required for versioned application digests")
    message = f"resqnet/{purpose}/v2:".encode("ascii") + value.encode("utf-8")
    mac = hmac.new(APP_HMAC_KEY.encode("utf-8"), message, hashlib.sha256).digest()
    return f"h2_{tag}_" + base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")


def purpose_secret_digest(purpose: str, value: str) -> str:
    """Create a purpose-bound digest using only the dedicated application key."""
    if purpose not in _PURPOSE_TAGS:
        raise ValueError("Invalid digest purpose")
    return _purpose_secret_v2(purpose, value)


def purpose_secret_candidates(purpose: str, value: str) -> list[str]:
    """Return only the active purpose-bound representation for indexed lookups."""
    return [purpose_secret_digest(purpose, value)]


def verify_purpose_secret_digest(purpose: str, value: str, stored_digest: str) -> bool:
    """Verify current purpose-bound or explicit legacy digest; never JWT-fallback after activation."""
    if not isinstance(stored_digest, str):
        return False
    tag = _PURPOSE_TAGS.get(purpose)
    if tag is None:
        return False
    if stored_digest.startswith(f"h2_{tag}_"):
        if not APP_HMAC_KEY:
            return False
        try:
            return hmac.compare_digest(_purpose_secret_v2(purpose, value), stored_digest)
        except ValueError:
            return False
    if stored_digest.startswith("h2_"):
        return False
    # Unversioned legacy digests are not accepted through the JWT signing key.
    return False


def purpose_digest(purpose: str, value: bytes, *, legacy_context: bytes) -> str:
    """Create a purpose-bound digest using only the dedicated application key."""
    if not APP_HMAC_KEY:
        raise RuntimeError("APP_HMAC_KEY is required for application digests")
    message = b"resqnet/" + purpose.encode("ascii") + b"/v2:" + value
    mac = hmac.new(APP_HMAC_KEY.encode("utf-8"), message, hashlib.sha256).digest()
    return "h2_" + base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")


def purpose_digest_candidates(purpose: str, value: bytes, *, legacy_context: bytes) -> list[str]:
    return [purpose_digest(purpose, value, legacy_context=legacy_context)]


def purpose_digest_matches(purpose: str, value: bytes, stored_digest: str | None, *, legacy_context: bytes) -> bool:
    return bool(stored_digest) and any(
        hmac.compare_digest(candidate, stored_digest)
        for candidate in purpose_digest_candidates(purpose, value, legacy_context=legacy_context)
    )


_MFA_V2_PREFIX = "fernet:v2:"
_RECOVERY_V2_PREFIX = "v2$"


def _legacy_mfa_fernet() -> Fernet:
    # Legacy ciphertext is readable only when an operator explicitly supplies
    # its dedicated compatibility key. Never derive an MFA key from JWT_SECRET_KEY.
    if not MFA_ENCRYPTION_LEGACY_KEY:
        raise ValueError("A legacy MFA key is required to decrypt unversioned MFA data")
    derived = hmac.new(MFA_ENCRYPTION_LEGACY_KEY.encode(), b"resqnet/admin-totp/encryption/v1", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def _current_mfa_fernet() -> Fernet:
    if MFA_ENCRYPTION_KEY:
        return Fernet(MFA_ENCRYPTION_KEY.encode("ascii"))
    raise RuntimeError("MFA_ENCRYPTION_KEY is required for MFA encryption")


def encrypt_totp_secret(secret: str) -> str:
    token = _current_mfa_fernet().encrypt(secret.encode()).decode()
    return f"{_MFA_V2_PREFIX}{token}"


def decrypt_totp_secret(ciphertext: str) -> str:
    if ciphertext.startswith(_MFA_V2_PREFIX):
        if not MFA_ENCRYPTION_KEY:
            raise ValueError("MFA_ENCRYPTION_KEY is required to decrypt versioned MFA data")
        token = ciphertext[len(_MFA_V2_PREFIX):]
        return _current_mfa_fernet().decrypt(token.encode()).decode()
    # Read pre-migration ciphertext only through its explicit, dedicated key.
    return _legacy_mfa_fernet().decrypt(ciphertext.encode()).decode()


def migrate_totp_ciphertext(ciphertext: str) -> str:
    """Return a v2 ciphertext for a controlled operator migration; never writes DB."""
    if not MFA_ENCRYPTION_KEY:
        raise RuntimeError("MFA_ENCRYPTION_KEY must be configured before MFA migration")
    if ciphertext.startswith(_MFA_V2_PREFIX):
        decrypt_totp_secret(ciphertext)
        return ciphertext
    return encrypt_totp_secret(decrypt_totp_secret(ciphertext))


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret: str, timestamp: float | None = None) -> str:
    stamp = time.time() if timestamp is None else timestamp
    key = base64.b32decode(secret + "=" * ((8 - len(secret) % 8) % 8), casefold=True)
    counter = int(stamp // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return f"{number % 1_000_000:06d}"


def verify_totp(secret: str, code: str, timestamp: float | None = None) -> bool:
    return matching_totp_step(secret, code, timestamp) is not None


def matching_totp_step(secret: str, code: str, timestamp: float | None = None) -> int | None:
    if not re.fullmatch(r"\d{6}", code or ""):
        return None
    stamp = time.time() if timestamp is None else timestamp
    current_step = int(stamp // 30)
    for step in (current_step - 1, current_step, current_step + 1):
        candidate = totp_code(secret, step * 30)
        if hmac.compare_digest(candidate, code):
            return step
    return None


def totp_provisioning_uri(secret: str, email: str) -> str:
    label = quote(f"ResQNet:{email}")
    issuer = quote("ResQNet")
    return f"otpauth://totp/{label}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30"


def recovery_code_digest(code: str) -> str:
    normalized = (code or "").replace("-", "").strip().upper()
    if not RECOVERY_CODE_HMAC_KEY:
        raise RuntimeError("RECOVERY_CODE_HMAC_KEY is required to issue or verify recovery codes")
    digest = hmac.new(RECOVERY_CODE_HMAC_KEY.encode("utf-8"), normalized.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{_RECOVERY_V2_PREFIX}{digest}"


def generate_recovery_codes(count: int = 10) -> tuple[list[str], list[str]]:
    codes = [secrets.token_hex(5).upper() for _ in range(count)]
    return codes, [recovery_code_digest(code) for code in codes]


def consume_recovery_code(code: str, digests: list[str]) -> list[str] | None:
    normalized = (code or "").replace("-", "").strip().upper()
    candidate_v2 = recovery_code_digest(normalized) if RECOVERY_CODE_HMAC_KEY else None
    for index, stored in enumerate(digests):
        matches = (
            stored.startswith(_RECOVERY_V2_PREFIX)
            and candidate_v2 is not None
            and hmac.compare_digest(candidate_v2, stored)
        )
        if matches:
            return digests[:index] + digests[index + 1:]
    return None
