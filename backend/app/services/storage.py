import hashlib
from pathlib import Path
from fastapi import HTTPException, status

from app.config import settings

ALLOWED_MIME_BY_EXT = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def detect_mime_from_bytes(filename: str, data: bytes) -> str:
    """Validate file extension and magic bytes; reject unsupported or empty files."""
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"File '{filename}' is empty")

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_MIME_BY_EXT:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file extension '{ext}'. Allowed: PDF, PNG, JPEG.",
        )

    if ext == ".pdf":
        if not data.lstrip().startswith(b"%PDF-"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File '{filename}' does not have a valid PDF header",
            )
        return "application/pdf"

    if ext == ".png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"File '{filename}' does not have a valid PNG signature",
            )
        return "image/png"

    # .jpg / .jpeg
    if not data.startswith(b"\xff\xd8\xff"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File '{filename}' does not have a valid JPEG signature",
        )
    return "image/jpeg"


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def save_document_bytes(
    firm_id: str,
    client_id: str,
    doc_id: str,
    filename: str,
    data: bytes,
    base_dir: Path | None = None,
) -> Path:
    root = base_dir or settings.storage_dir
    ext = Path(filename).suffix.lower() or ".bin"
    target_dir = root / firm_id / client_id / doc_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / f"original{ext}"
    target_path.write_bytes(data)
    return target_path
