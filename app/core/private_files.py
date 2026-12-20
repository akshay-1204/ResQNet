"""Local private-file permission helpers for operator-managed secrets."""
from __future__ import annotations

import csv
import os
import re
import subprocess
from pathlib import Path


def _windows_operator_sid() -> str:
    result = subprocess.run(
        ["whoami.exe", "/user", "/fo", "csv", "/nh"],
        capture_output=True, text=True, check=True, timeout=10,
    )
    rows = list(csv.reader(result.stdout.splitlines()))
    sid = rows[0][-1].strip() if rows and len(rows[0]) >= 2 else ""
    if not re.fullmatch(r"S-1-\d+(?:-\d+)+", sid):
        raise PermissionError("Could not resolve the current Windows account SID")
    return sid


def secure_private_file(path: Path, *, operator_rights: str = "M") -> None:
    """Use an owner-only POSIX mode or protected Windows operator/admin DACL."""
    if operator_rights not in {"R", "M"}:
        raise ValueError("operator_rights must be R or M")
    path = Path(path)
    if path.is_symlink():
        raise PermissionError("Refusing to change permissions on a symbolic link")
    if os.name != "nt":
        path.chmod(0o600)
        return

    sid = _windows_operator_sid()
    command = [
        "icacls.exe", str(path), "/inheritance:r", "/remove:g",
        "*S-1-1-0", "*S-1-5-11", "*S-1-5-32-545", "/grant:r",
        f"*{sid}:({operator_rights})", "*S-1-5-18:(F)", "*S-1-5-32-544:(F)",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=15, check=False)
    if result.returncode != 0:
        raise PermissionError("Windows refused the private-file ACL update")
