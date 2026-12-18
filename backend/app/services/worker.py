from datetime import datetime, timezone
import threading
import time
import uuid
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.database import SessionLocal
from app.models import (
    ClientWorkspace,
    Document,
    DocumentChunk,
    DocumentPage,
    ExtractedInvoice,
    ProcessingJob,
)
from app.services.processor import StageError, process_document_pipeline


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def cleanup_document_artifacts(db: Session, doc_id: str) -> None:
    """Remove any prior pages, invoices, chunks, and FTS entries so retries never duplicate output."""
    if db.bind and db.bind.dialect.name == "sqlite":
        db.execute(text("DELETE FROM chunks_fts WHERE document_id = :doc_id"), {"doc_id": doc_id})
    db.query(DocumentChunk).filter(DocumentChunk.document_id == doc_id).delete()
    db.query(ExtractedInvoice).filter(ExtractedInvoice.document_id == doc_id).delete()
    db.query(DocumentPage).filter(DocumentPage.document_id == doc_id).delete()
    db.flush()


def recover_stale_jobs(db: Session) -> int:
    """Recover jobs left in Processing state after an unexpected worker/process restart."""
    stale_jobs = db.query(ProcessingJob).filter(ProcessingJob.status == "Processing").all()
    recovered = 0
    for job in stale_jobs:
        doc = db.get(Document, job.document_id)
        if job.attempts < job.max_attempts:
            job.status = "Queued"
            job.locked_at = None
            job.worker_id = None
            if doc:
                doc.status = "Queued"
        else:
            job.status = "Failed"
            job.failure_stage = job.failure_stage or "extraction"
            job.error_message = "Exceeded max retry attempts after restart"
            if doc:
                doc.status = "Failed"
                doc.failure_stage = job.failure_stage
                doc.error_message = job.error_message
        recovered += 1
    db.commit()
    return recovered


def process_single_job(db: Session, job_id: str, worker_id: str = "worker-1") -> str:
    """Execute one job idempotently and return its resulting status ('Ready' | 'Failed')."""
    job = db.get(ProcessingJob, job_id)
    if not job:
        return "Missing"

    doc = db.get(Document, job.document_id)
    if not doc:
        job.status = "Failed"
        job.failure_stage = "extraction"
        job.error_message = "Associated document record not found"
        db.commit()
        return "Failed"

    now = _utcnow()
    job.status = "Processing"
    job.attempts += 1
    job.locked_at = now
    job.worker_id = worker_id
    job.failure_stage = None
    job.error_message = None

    doc.status = "Processing"
    doc.failure_stage = None
    doc.error_message = None
    db.commit()

    try:
        # Clean partial artifacts from any prior attempt and commit immediately so we don't hold a SQLite write lock during OCR/Vision
        cleanup_document_artifacts(db, doc.id)
        db.commit()

        if job.simulate_transient_error:
            # Consume the simulated transient fault so the next retry succeeds cleanly
            job.simulate_transient_error = False
            raise StageError("extraction", "Simulated transient extraction error (safe to retry)")

        page_count = process_document_pipeline(db, doc)

        doc.page_count = page_count
        doc.status = "Ready"
        doc.failure_stage = None
        doc.error_message = None

        job.status = "Ready"
        job.failure_stage = None
        job.error_message = None
        job.locked_at = None

        # Bump workspace index_version ONLY when the document is fully Ready
        workspace = db.get(ClientWorkspace, doc.client_workspace_id)
        if workspace:
            workspace.index_version += 1

        db.commit()
        return "Ready"

    except StageError as exc:
        db.rollback()
        cleanup_document_artifacts(db, doc.id)
        job = db.get(ProcessingJob, job_id)
        doc = db.get(Document, job.document_id) if job else None
        if job:
            job.status = "Failed"
            job.failure_stage = exc.stage
            job.error_message = exc.message
            job.locked_at = None
            job.simulate_transient_error = False
        if doc:
            doc.status = "Failed"
            doc.failure_stage = exc.stage
            doc.error_message = exc.message
        db.commit()
        return "Failed"

    except Exception as exc:
        db.rollback()
        cleanup_document_artifacts(db, doc.id)
        job = db.get(ProcessingJob, job_id)
        doc = db.get(Document, job.document_id) if job else None
        if job:
            job.status = "Failed"
            job.failure_stage = "extraction"
            job.error_message = f"Unexpected error: {exc}"
            job.locked_at = None
            job.simulate_transient_error = False
        if doc:
            doc.status = "Failed"
            doc.failure_stage = "extraction"
            doc.error_message = f"Unexpected error: {exc}"
        db.commit()
        return "Failed"


def claim_and_process_next(session_factory: sessionmaker = SessionLocal, worker_id: str = "worker-1") -> bool:
    """Claim one Queued job and process it. Returns True if a job was processed."""
    db = session_factory()
    try:
        now = _utcnow()
        job = (
            db.query(ProcessingJob)
            .filter(ProcessingJob.status == "Queued", ProcessingJob.next_run_at <= now)
            .order_by(ProcessingJob.created_at.asc())
            .first()
        )
        if not job:
            return False
        job_id = job.id
    finally:
        db.close()

    db_run = session_factory()
    try:
        process_single_job(db_run, job_id, worker_id=worker_id)
        return True
    finally:
        db_run.close()


class BackgroundWorker:
    def __init__(self, session_factory: sessionmaker = SessionLocal, poll_interval: float = 0.5):
        self.session_factory = session_factory
        self.poll_interval = poll_interval
        self.worker_id = f"worker-{uuid.uuid4().hex[:6]}"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        db = self.session_factory()
        try:
            recover_stale_jobs(db)
        finally:
            db.close()

        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="practice-desk-worker")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                processed = claim_and_process_next(self.session_factory, worker_id=self.worker_id)
                if not processed:
                    self._stop_event.wait(self.poll_interval)
            except Exception:
                self._stop_event.wait(self.poll_interval)
