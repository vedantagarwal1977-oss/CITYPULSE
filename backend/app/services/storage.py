"""Local evidence storage.

Files stay on the same disk as the database — no bucket, no key, no cost. Two
things changed from the first version, both risk fixes:

* uploads are validated (content type + size) instead of writing whatever
  arrives, and
* filenames are still generated server-side, so a hostile filename cannot
  escape the upload directory.
"""

from __future__ import annotations

import logging
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from .. import config
from .errors import ValidationError

logger = logging.getLogger("citypulse.storage")

UPLOAD_DIR = config.UPLOAD_DIR
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

EXTENSION_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "image/heif": ".heif",
    "image/gif": ".gif",
}

MAX_UPLOAD_BYTES = int(config.MAX_UPLOAD_MB * 1024 * 1024)


def _matches_image_signature(content_type: str, payload: bytes) -> bool:
    if content_type in {"image/jpeg", "image/jpg"}:
        return payload.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return payload.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/webp":
        return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"
    if content_type == "image/gif":
        return payload.startswith((b"GIF87a", b"GIF89a"))
    if content_type in {"image/heic", "image/heif"}:
        if len(payload) < 12 or payload[4:8] != b"ftyp":
            return False
        brands = {payload[8:12]}
        brands.update(payload[index : index + 4] for index in range(16, min(len(payload), 64), 4))
        return bool(brands & {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"})
    return False


def read_validated_upload(file: UploadFile) -> tuple[str, bytes]:
    """Read a supported raster upload with a strict size and signature check."""
    if file is None or not file.filename:
        raise ValidationError("No file received.")

    content_type = (file.content_type or "").lower().split(";")[0].strip()
    if content_type not in EXTENSION_BY_TYPE:
        raise ValidationError(
            f"Unsupported image type '{content_type}'.",
            extra={"allowed": sorted(EXTENSION_BY_TYPE)},
        )

    payload = file.file.read(MAX_UPLOAD_BYTES + 1)
    file.file.seek(0)
    if len(payload) > MAX_UPLOAD_BYTES:
        raise ValidationError(f"Image is larger than the {config.MAX_UPLOAD_MB:.0f} MB limit.")
    if not payload:
        raise ValidationError("The uploaded file is empty.")
    if not _matches_image_signature(content_type, payload):
        raise ValidationError("The uploaded file content does not match its declared image type.")
    return content_type, payload


def save_upload(file: UploadFile) -> str:
    """Persist an uploaded photo and return its public URL path."""
    content_type, payload = read_validated_upload(file)
    suffix = EXTENSION_BY_TYPE[content_type]
    name = f"{uuid4().hex}{suffix}"
    destination = UPLOAD_DIR / name
    destination.write_bytes(payload)
    logger.info("Stored upload %s (%s bytes)", name, len(payload))
    return f"/uploads/{name}"


def upload_stats() -> dict:
    files = [path for path in UPLOAD_DIR.glob("*") if path.is_file()]
    return {
        "directory": str(UPLOAD_DIR),
        "files": len(files),
        "bytes": sum(path.stat().st_size for path in files),
        "max_upload_mb": config.MAX_UPLOAD_MB,
    }
