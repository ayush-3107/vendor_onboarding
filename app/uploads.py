"""Tiny file store for vendor documents. Files are validated by content (magic bytes), not by the
extension or the client-supplied content type, and are addressed only by a random id."""
import re
import secrets
import shutil

from app import config

ID_RE = re.compile(r"^F-[0-9a-f]{12}$")
MAGIC = [
    (b"%PDF-", "pdf", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
]
MIME_BY_EXT = {ext: mime for _, ext, mime in MAGIC} | {"webp": "image/webp"}


class UploadError(ValueError):
    pass


def _sniff(data: bytes) -> tuple[str, str]:
    for sig, ext, mime in MAGIC:
        if data.startswith(sig):
            return ext, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise UploadError("Unsupported file type. Upload a PDF, PNG, JPEG or WebP.")


def save(data: bytes, filename: str | None) -> dict:
    if not data:
        raise UploadError("The file is empty.")
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise UploadError(f"File is larger than {config.MAX_UPLOAD_MB} MB.")
    ext, mime = _sniff(data)
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    file_id = "F-" + secrets.token_hex(6)
    (config.UPLOAD_DIR / f"{file_id}.{ext}").write_bytes(data)
    name = re.sub(r"[^\w.\- ]", "_", (filename or f"document.{ext}"))[:80]
    return {"file_id": file_id, "filename": name, "mime": mime, "size": len(data)}


def load(file_id: str | None) -> tuple[bytes, str] | None:
    if not file_id or not ID_RE.match(file_id):
        return None
    for ext, mime in MIME_BY_EXT.items():
        p = config.UPLOAD_DIR / f"{file_id}.{ext}"
        if p.exists():
            return p.read_bytes(), mime
    return None


def prune(max_age_hours: int | None = None) -> int:
    """Delete uploaded files older than the TTL (called at startup). Returns how many were removed."""
    import time

    ttl = (config.UPLOAD_TTL_HOURS if max_age_hours is None else max_age_hours) * 3600
    if ttl <= 0 or not config.UPLOAD_DIR.exists():
        return 0
    removed = 0
    for p in config.UPLOAD_DIR.iterdir():
        try:
            if p.is_file() and time.time() - p.stat().st_mtime > ttl:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def clear() -> None:
    if config.UPLOAD_DIR.exists():
        shutil.rmtree(config.UPLOAD_DIR, ignore_errors=True)