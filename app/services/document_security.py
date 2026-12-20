from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile
import os
import re
import subprocess
import csv

_WINDOWS_SECURED_STORAGE_ROOTS: set[str] = set()

import pymupdf
from docx import Document as WordDocument

DEFAULT_MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_DOCX_ENTRIES = 2000
ALLOWED_MIME_TYPES = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
    },
}


def safe_original_filename(value: str | None) -> str:
    name = Path(value or "document").name
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip(" .")
    return name[:240] or "document"


def max_document_bytes() -> int:
    """Read a bounded upload limit; reject malformed configuration closed."""
    raw = os.getenv("RESQNET_DOCUMENT_MAX_BYTES")
    if raw is None:
        return DEFAULT_MAX_DOCUMENT_BYTES
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("RESQNET_DOCUMENT_MAX_BYTES must be an integer") from exc
    if not 1024 <= value <= 100 * 1024 * 1024:
        raise RuntimeError("RESQNET_DOCUMENT_MAX_BYTES must be between 1024 and 104857600")
    return value


def max_document_batch_files() -> int:
    raw = os.getenv("RESQNET_DOCUMENT_BATCH_MAX_FILES", "10")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError("RESQNET_DOCUMENT_BATCH_MAX_FILES must be an integer") from exc
    if not 1 <= value <= 25:
        raise RuntimeError("RESQNET_DOCUMENT_BATCH_MAX_FILES must be between 1 and 25")
    return value


def validate_document_bytes(content: bytes, extension: str, content_type: str | None = None) -> None:
    extension = extension.lower()
    if extension not in ALLOWED_MIME_TYPES:
        raise ValueError("Only PDF and DOCX files are allowed")
    if not content or len(content) > max_document_bytes():
        raise ValueError("Document file is empty or exceeds the configured size limit")
    if content_type and content_type.lower().split(";", 1)[0].strip() not in ALLOWED_MIME_TYPES[extension]:
        raise ValueError("Document MIME type does not match the supported file type")
    if extension == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise ValueError("Uploaded file is not a valid PDF")
        try:
            with pymupdf.open(stream=content, filetype="pdf") as pdf:
                if pdf.needs_pass:
                    raise ValueError("Password-protected PDFs are not supported")
                if not pdf.is_pdf or pdf.page_count == 0:
                    raise ValueError("PDF has no readable pages")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Uploaded PDF is malformed or unreadable") from exc
        return
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_DOCX_ENTRIES:
                raise ValueError("DOCX contains too many archive entries")
            if sum(item.file_size for item in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise ValueError("DOCX expanded content exceeds the allowed limit")
            names = set(archive.namelist())
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ValueError("Uploaded file is not a valid DOCX")
            if any(Path(name).is_absolute() or ".." in Path(name).parts for name in names):
                raise ValueError("DOCX contains an unsafe archive path")
        WordDocument(BytesIO(content))
    except ValueError:
        raise
    except (BadZipFile, OSError, KeyError, Exception) as exc:
        raise ValueError("Uploaded file is malformed or unreadable") from exc


def document_storage_root() -> Path:
    configured = os.getenv("RESQNET_DOCUMENT_STORAGE_DIRECTORY")
    root = Path(configured).expanduser() if configured else Path(__file__).resolve().parents[2] / "uploads" / "documents"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    resolved = root.resolve()
    # On POSIX, policy documents may contain sensitive emergency guidance or
    # operational details. Keep storage private on POSIX and Windows.
    if os.name != "nt":
        resolved.chmod(0o700)
    else:
        _secure_windows_storage_acl(resolved)
    return resolved


def _secure_windows_storage_acl(root: Path) -> None:
    """Restrict existing and future policy files to this account and admins."""
    key = str(root).casefold()
    if key in _WINDOWS_SECURED_STORAGE_ROOTS:
        return
    # Do not let recursive ACL operations follow a junction/symlink outside
    # the configured policy store.
    for current, directories, files in os.walk(root, followlinks=False):
        for name in directories + files:
            candidate = Path(current) / name
            try:
                info = candidate.lstat()
            except OSError as exc:
                raise RuntimeError("Cannot safely inspect the policy storage tree") from exc
            if candidate.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                raise RuntimeError("Policy storage cannot contain reparse points")

    try:
        identity = subprocess.run(
            ["whoami.exe", "/user", "/fo", "csv", "/nh"],
            capture_output=True, text=True, check=True, timeout=5,
        )
        rows = list(csv.reader(identity.stdout.splitlines()))
        user_sid = rows[0][-1].strip() if rows and len(rows[0]) >= 2 else ""
        if not re.fullmatch(r"S-1-\d+(?:-\d+)+", user_sid):
            raise ValueError("Windows account SID was not returned")
        broad_groups = ["*S-1-1-0", "*S-1-5-11", "*S-1-5-32-545"]
        removed = subprocess.run(
            ["icacls.exe", str(root), "/inheritance:r", "/remove:g", *broad_groups, "/T", "/C"],
            capture_output=True, text=True, timeout=30,
        )
        if removed.returncode != 0:
            raise RuntimeError("Windows refused broad policy storage ACL removal")
        result = subprocess.run(
            [
                "icacls.exe", str(root), "/grant:r",
                f"*{user_sid}:(OI)(CI)F",
                "*S-1-5-18:(OI)(CI)F",       # LOCAL SYSTEM
                "*S-1-5-32-544:(OI)(CI)F",  # BUILTIN\\Administrators
                "/T", "/C",
            ],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError("Windows refused the policy storage ACL update")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise RuntimeError("Cannot secure Windows policy storage permissions") from exc
    _WINDOWS_SECURED_STORAGE_ROOTS.add(key)
