import io
import json
from pathlib import Path
import uuid
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import TenantContext, require_client_access
from app.models import Document, DocumentPage, ExtractedInvoice, ProcessingJob
from app.schemas import BatchUploadResponse, DocumentOut, JobOut, UploadItemResult
from app.services.storage import compute_sha256, detect_mime_from_bytes, save_document_bytes

router = APIRouter(prefix="/api/firms/{firm_id}/clients/{client_id}", tags=["documents"])


@router.post("/documents", response_model=BatchUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_documents(
    files: list[UploadFile] = File(...),
    simulate_transient_error: bool = Query(default=False),
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No files provided")

    max_bytes = settings.max_file_size_mb * 1024 * 1024
    existing_count = (
        db.query(Document)
        .filter(
            Document.firm_id == ctx.firm.id,
            Document.client_workspace_id == ctx.client.id,
            Document.status != "Failed",
        )
        .count()
    )

    results: list[UploadItemResult] = []
    new_docs_in_batch = 0

    for upload in files:
        filename = upload.filename or "unnamed"
        data = await upload.read()

        if len(data) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"File '{filename}' exceeds max size of {settings.max_file_size_mb} MB",
            )

        mime_type = detect_mime_from_bytes(filename, data)
        sha256 = compute_sha256(data)

        # Exact-bytes deduplication scoped to the client workspace
        existing_doc = (
            db.query(Document)
            .filter(
                Document.firm_id == ctx.firm.id,
                Document.client_workspace_id == ctx.client.id,
                Document.sha256 == sha256,
                Document.status != "Failed",
            )
            .first()
        )
        if existing_doc:
            existing_job = (
                db.query(ProcessingJob)
                .filter(ProcessingJob.document_id == existing_doc.id)
                .order_by(ProcessingJob.created_at.desc())
                .first()
            )
            results.append(
                UploadItemResult(
                    document_id=existing_doc.id,
                    job_id=existing_job.id if existing_job else "",
                    filename=existing_doc.filename,
                    sha256=sha256,
                    status=existing_doc.status,  # type: ignore[arg-type]
                    deduplicated=True,
                )
            )
            continue

        if existing_count + new_docs_in_batch >= settings.max_docs_per_client:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Client workspace limit of {settings.max_docs_per_client} documents reached",
            )

        doc_id = str(uuid.uuid4())
        stored_path = save_document_bytes(ctx.firm.id, ctx.client.id, doc_id, filename, data)

        doc = Document(
            id=doc_id,
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.client.id,
            uploaded_by=ctx.user.id,
            filename=filename,
            mime_type=mime_type,
            byte_size=len(data),
            sha256=sha256,
            storage_path=str(stored_path),
            status="Queued",
        )
        db.add(doc)
        db.flush()

        job = ProcessingJob(
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.client.id,
            document_id=doc.id,
            status="Queued",
            simulate_transient_error=simulate_transient_error,
        )
        db.add(job)
        db.flush()

        new_docs_in_batch += 1
        results.append(
            UploadItemResult(
                document_id=doc.id,
                job_id=job.id,
                filename=doc.filename,
                sha256=sha256,
                status="Queued",
                deduplicated=False,
            )
        )

    db.commit()
    return BatchUploadResponse(uploaded=results)


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(ctx: TenantContext = Depends(require_client_access), db: Session = Depends(get_db)):
    return (
        db.query(Document)
        .filter(Document.firm_id == ctx.firm.id, Document.client_workspace_id == ctx.client.id)
        .order_by(Document.created_at.desc())
        .all()
    )


@router.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(
    doc_id: str,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    doc = (
        db.query(Document)
        .filter(
            Document.id == doc_id,
            Document.firm_id == ctx.firm.id,
            Document.client_workspace_id == ctx.client.id,
        )
        .first()
    )
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return doc


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    job_id: str,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    job = (
        db.query(ProcessingJob)
        .filter(
            ProcessingJob.id == job_id,
            ProcessingJob.firm_id == ctx.firm.id,
            ProcessingJob.client_workspace_id == ctx.client.id,
        )
        .first()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry_failed_job(
    job_id: str,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    job = (
        db.query(ProcessingJob)
        .filter(
            ProcessingJob.id == job_id,
            ProcessingJob.firm_id == ctx.firm.id,
            ProcessingJob.client_workspace_id == ctx.client.id,
        )
        .first()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.status != "Failed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Job is '{job.status}', not 'Failed'")
    if job.attempts >= job.max_attempts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Retry limit reached ({job.attempts}/{job.max_attempts})",
        )

    doc = db.get(Document, job.document_id)
    job.status = "Queued"
    job.failure_stage = None
    job.error_message = None
    if doc:
        doc.status = "Queued"
        doc.failure_stage = None
        doc.error_message = None
    db.commit()
    db.refresh(job)
    return job


def _build_extraction_payload(db: Session, doc: Document) -> dict:
    pages = (
        db.query(DocumentPage)
        .filter(DocumentPage.document_id == doc.id)
        .order_by(DocumentPage.page_number.asc())
        .all()
    )
    invoice = db.query(ExtractedInvoice).filter(ExtractedInvoice.document_id == doc.id).first()

    return {
        "document_id": doc.id,
        "firm_id": doc.firm_id,
        "client_workspace_id": doc.client_workspace_id,
        "filename": doc.filename,
        "mime_type": doc.mime_type,
        "status": doc.status,
        "page_count": doc.page_count,
        "pages": [
            {
                "page_number": p.page_number,
                "extraction_method": p.extraction_method,
                "transcription": p.transcription,
                "structured": json.loads(p.structured_json or "{}"),
                "warnings": json.loads(p.warnings_json or "[]"),
                "flagged_regions": json.loads(p.flagged_regions_json or "[]"),
                "image_url": f"/api/firms/{doc.firm_id}/clients/{doc.client_workspace_id}/documents/{doc.id}/pages/{p.page_number}/image",
            }
            for p in pages
        ],
        "invoice": (
            {
                "vendor": invoice.vendor,
                "invoice_number": invoice.invoice_number,
                "invoice_date": invoice.invoice_date,
                "currency": invoice.currency,
                "displayed_total": invoice.displayed_total,
                "computed_total": invoice.computed_total,
                "has_total_mismatch": invoice.has_total_mismatch,
                "line_items": json.loads(invoice.line_items_json or "[]"),
                "citations": json.loads(invoice.citations_json or "{}"),
                "warnings": json.loads(invoice.warnings_json or "[]"),
            }
            if invoice
            else None
        ),
    }


@router.get("/documents/{doc_id}/extraction")
def get_document_extraction(
    doc_id: str,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    doc = (
        db.query(Document)
        .filter(
            Document.id == doc_id,
            Document.firm_id == ctx.firm.id,
            Document.client_workspace_id == ctx.client.id,
        )
        .first()
    )
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return _build_extraction_payload(db, doc)


@router.get("/documents/{doc_id}/export")
def export_document_json(
    doc_id: str,
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    doc = (
        db.query(Document)
        .filter(
            Document.id == doc_id,
            Document.firm_id == ctx.firm.id,
            Document.client_workspace_id == ctx.client.id,
        )
        .first()
    )
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    payload = _build_extraction_payload(db, doc)
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": f'attachment; filename="{doc.filename}.extraction.json"'},
    )


@router.get("/documents/{doc_id}/pages/{page_number}/image")
def get_page_image(
    doc_id: str,
    page_number: int,
    bbox: str | None = Query(default=None, description="Normalized 0..1000 bbox: x0,y0,x1,y1"),
    crop: bool = Query(default=False),
    ctx: TenantContext = Depends(require_client_access),
    db: Session = Depends(get_db),
):
    page = (
        db.query(DocumentPage)
        .filter(
            DocumentPage.document_id == doc_id,
            DocumentPage.firm_id == ctx.firm.id,
            DocumentPage.client_workspace_id == ctx.client.id,
            DocumentPage.page_number == page_number,
        )
        .first()
    )
    if not page or not page.image_path or not Path(page.image_path).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page image not found")

    if not bbox:
        return Response(content=Path(page.image_path).read_bytes(), media_type="image/png")

    try:
        parts = [float(v) for v in bbox.split(",")]
        if len(parts) != 4:
            raise ValueError("Expected 4 coordinates")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid bbox: {exc}")

    with Image.open(page.image_path) as im:
        img = im.convert("RGBA")
        w, h = img.size
        x0 = max(0, int((parts[0] / 1000.0) * w))
        y0 = max(0, int((parts[1] / 1000.0) * h))
        x1 = min(w, int((parts[2] / 1000.0) * w))
        y1 = min(h, int((parts[3] / 1000.0) * h))

        if crop and x1 > x0 and y1 > y0:
            pad = 12
            cropped = img.crop((max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad)))
            buf = io.BytesIO()
            cropped.convert("RGB").save(buf, format="PNG")
            return Response(content=buf.getvalue(), media_type="image/png")

        overlay = Image.new("RGBA", img.size, (255, 255, 255, 0))
        draw = ImageDraw.Draw(overlay)
        draw.rectangle([x0, y0, x1, y1], fill=(255, 215, 0, 75), outline=(220, 38, 38, 220), width=3)
        combined = Image.alpha_composite(img, overlay).convert("RGB")
        buf = io.BytesIO()
        combined.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")
