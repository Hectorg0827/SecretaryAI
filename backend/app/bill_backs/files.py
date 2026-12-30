"""Private storage for bill back documents. Only the server can read or write it."""
from __future__ import annotations

import hashlib
import re

from app.order_entry.read import MAX_FILE, Unreadable, suffix

BUCKET = "bill-back-documents"
_SIGNATURES = {".pdf": ("application/pdf", (b"%PDF",)), ".png": ("image/png", (b"\x89PNG",)), ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
               ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)), ".gif": ("image/gif", (b"GIF8",)),
               ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", (b"PK",)),
               ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", (b"PK",)),
               ".csv": ("text/csv", ()), ".txt": ("text/plain", ())}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inspect(name: str, data: bytes) -> tuple[str, str]:
    """(type, fingerprint). Refuses anything whose content does not match its name."""
    known = _SIGNATURES.get(suffix(name))
    if known is None:
        raise Unreadable("this kind of file is not accepted. Use PDF, a photo, Excel, Word or CSV")
    if not data:
        raise Unreadable("it is empty")
    if len(data) > MAX_FILE:
        raise Unreadable("it is larger than 8 MB")
    mime, starts = known
    if (starts and not data.startswith(starts)) or (not starts and b"\x00" in data[:4096]):
        raise Unreadable("the file does not match its name")
    return mime, digest(data)


def _key(company_id: str, request_id: str, sha: str) -> str:
    key = f"{company_id}/{request_id}/{sha}"
    if not re.fullmatch(r"[0-9a-f-]{36}/[0-9a-f-]{36}/[0-9a-f]{64}", key):
        raise ValueError("Invalid document path")
    return key


def store(db, company_id: str, request_id: str, sha: str, mime: str, data: bytes) -> str:
    key = _key(company_id, request_id, sha)
    # Same content, same path: writing it again after an interrupted try is harmless.
    db.storage.from_(BUCKET).upload(path=key, file=data, file_options={"content-type": mime, "upsert": "true"})
    return key


def load(db, document: dict) -> bytes:
    """The stored bytes, only when they are exactly what was stored."""
    key = _key(str(document["company_id"]), str(document["request_id"]), document["sha256"])
    data = bytes(db.storage.from_(BUCKET).download(key))
    if digest(data) != document["sha256"]:
        raise ValueError("The stored document changed")
    return data
