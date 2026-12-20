"""Private local and S3 storage for original administrator policy documents.

Database fields keep an opaque local path or ``s3://bucket/key`` reference;
this module never creates or returns public object URLs.
"""
from __future__ import annotations

import base64
from hashlib import sha256
import os
from pathlib import Path
import re
from secrets import token_hex
from typing import Any
from urllib.parse import urlsplit

from app.services.document_security import (
    document_storage_root,
    safe_original_filename,
    validate_document_bytes,
)

MAX_STORED_DOCUMENT_BYTES = 100 * 1024 * 1024
_MIME_BY_EXTENSION = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class DocumentStorageError(RuntimeError):
    """Sanitized storage failure safe to return to application callers."""


def storage_provider() -> str:
    provider = os.getenv("RESQNET_DOCUMENT_STORAGE_PROVIDER", "local").strip().lower()
    if provider not in {"local", "s3"}:
        raise DocumentStorageError("Document storage provider configuration is invalid")
    return provider


def _bucket() -> str:
    bucket = os.getenv("AWS_S3_BUCKET_NAME", "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise DocumentStorageError("S3 document storage is not configured")
    return bucket


def _s3_client():
    try:
        import boto3
        from botocore.config import Config

        region = os.getenv("AWS_DEFAULT_REGION", "").strip()
        if not region:
            raise DocumentStorageError("S3 document storage is not configured")
        return boto3.client(
            "s3",
            region_name=region,
            config=Config(
                connect_timeout=5,
                read_timeout=20,
                retries={"max_attempts": 2, "mode": "standard"},
                signature_version="s3v4",
            ),
        )
    except DocumentStorageError:
        raise
    except Exception:
        raise DocumentStorageError("S3 document storage is unavailable") from None


def _safe_s3_reference(reference: str) -> tuple[str, str]:
    parts = urlsplit(reference)
    bucket = _bucket()
    key = parts.path.lstrip("/")
    if (parts.scheme != "s3" or parts.netloc != bucket or parts.query or parts.fragment
            or not key.startswith("documents/")
            or any(segment in {"", ".", ".."} for segment in key.split("/"))):
        raise DocumentStorageError("Stored document reference is invalid")
    return bucket, key


def _local_path(reference: str) -> Path:
    try:
        path = Path(reference).resolve(strict=True)
        root = document_storage_root().resolve(strict=True)
        if root not in path.parents or not path.is_file():
            raise DocumentStorageError("Stored document was not found")
        return path
    except DocumentStorageError:
        raise
    except OSError:
        raise DocumentStorageError("Stored document was not found") from None


def store_document(
    content: bytes,
    filename: str,
    content_type: str | None,
    *,
    local_root: Path | None = None,
) -> str:
    """Validate, privately store and return an opaque storage reference."""
    safe_name = safe_original_filename(filename)
    extension = Path(safe_name).suffix.lower()
    validate_document_bytes(content, extension, content_type)
    expected_type = _MIME_BY_EXTENSION[extension]
    digest = sha256(content).hexdigest()

    # An explicit local root remains available to isolated callers; ordinary
    # application uploads follow the configured provider (local by default).
    if local_root is not None or storage_provider() == "local":
        root = (local_root or document_storage_root()).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        target = (root / f"{token_hex(16)}{extension}").resolve()
        if target.parent != root:
            raise DocumentStorageError("Document storage path is invalid")
        try:
            target.write_bytes(content)
            if os.name != "nt":
                target.chmod(0o600)
            if target.stat().st_size != len(content) or sha256(target.read_bytes()).hexdigest() != digest:
                target.unlink(missing_ok=True)
                raise DocumentStorageError("Document integrity verification failed")
            return str(target)
        except DocumentStorageError:
            raise
        except OSError:
            target.unlink(missing_ok=True)
            raise DocumentStorageError("Document could not be stored") from None

    bucket = _bucket()
    key = f"documents/{token_hex(16)}{extension}"
    checksum = base64.b64encode(bytes.fromhex(digest)).decode("ascii")
    try:
        client = _s3_client()
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=content,
            ContentLength=len(content),
            ContentType=expected_type,
            ChecksumAlgorithm="SHA256",
            ChecksumSHA256=checksum,
            ServerSideEncryption="AES256",
            Metadata={"sha256": digest},
        )
        head = client.head_object(Bucket=bucket, Key=key)
        if (head.get("ContentLength") != len(content)
                or head.get("ContentType") != expected_type
                or head.get("ServerSideEncryption") != "AES256"
                or (head.get("Metadata") or {}).get("sha256") != digest):
            raise DocumentStorageError("Stored document integrity verification failed")
        return f"s3://{bucket}/{key}"
    except DocumentStorageError:
        raise
    except Exception:
        # Never propagate SDK exception text: it can include request details.
        raise DocumentStorageError("Document could not be stored in S3") from None


def read_document(reference: str, *, expected_sha256: str | None = None) -> bytes:
    """Read a private object and verify it against its persisted digest."""
    if reference.startswith("s3://"):
        bucket, key = _safe_s3_reference(reference)
        try:
            response = _s3_client().get_object(Bucket=bucket, Key=key)
            body = response["Body"]
            content = body.read(MAX_STORED_DOCUMENT_BYTES + 1)
            body.close()
            if len(content) > MAX_STORED_DOCUMENT_BYTES:
                raise DocumentStorageError("Stored document exceeds the allowed size")
            metadata_digest = (response.get("Metadata") or {}).get("sha256")
        except DocumentStorageError:
            raise
        except Exception:
            raise DocumentStorageError("Stored document could not be retrieved") from None
        actual_digest = sha256(content).hexdigest()
        if metadata_digest != actual_digest or (expected_sha256 and actual_digest != expected_sha256):
            raise DocumentStorageError("Stored document integrity verification failed")
        return content

    path = _local_path(reference)
    try:
        if path.stat().st_size > MAX_STORED_DOCUMENT_BYTES:
            raise DocumentStorageError("Stored document exceeds the allowed size")
        content = path.read_bytes()
    except DocumentStorageError:
        raise
    except OSError:
        raise DocumentStorageError("Stored document could not be retrieved") from None
    if expected_sha256 and sha256(content).hexdigest() != expected_sha256:
        raise DocumentStorageError("Stored document integrity verification failed")
    return content


def discard_local_document(reference: str) -> None:
    """Remove an uncommitted local upload; never attempts S3 deletion."""
    if reference.startswith("s3://"):
        return
    try:
        _local_path(reference).unlink(missing_ok=True)
    except (DocumentStorageError, OSError):
        return
