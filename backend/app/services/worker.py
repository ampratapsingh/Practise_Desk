from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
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


def recover_stale_jobs(db: Session, stale_after_seconds: int = 0) -> int:
    """
    Recover jobs left in Processing state after a crash or hang.
    If stale_after_seconds > 0, only recover jobs locked longer than that threshold.
    """
    query = db.query(ProcessingJob).filter(ProcessingJob.status == "Processing")
    if stale_after_seconds > 0:
        cutoff = _utcnow() - timedelta(seconds=stale_after_seconds)
        query = query.filter(ProcessingJob.locked_at != None, ProcessingJob.locked_at < cutoff)  # noqa: E711

    stale_jobs = query.all()
    if not stale_jobs:
        return 0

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
            job.error_message = "Exceeded max retry attempts after timeout/restart"
            if doc:
                doc.status = "Failed"
                doc.failure_stage = job.failure_stage
                doc.error_message = job.error_message
        recovered += 1
    db.commit()
    return recovered


def _execute_claimed_job(db: Session, job_id: str) -> str:
    """Execute an already-claimed (Processing) job idempotently."""
    job = db.get(ProcessingJob, job_id)
    if not job:
        return "Missing"

    doc = db.get(Document, job.document_id)
    if not doc:
        job.status = "Failed"
        job.failure_stage = "extraction"
        job.error_message = "Associated document record not found"
        job.locked_at = None
        db.commit()
        return "Failed"

    try:
        # Commit cleanup immediately so we do not hold a SQLite write lock during OCR/Vision
        cleanup_document_artifacts(db, doc.id)
        db.commit()

        if job.simulate_transient_error:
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


def process_single_job(db: Session, job_id: str, worker_id: str = "worker-1") -> str:
    """Claim (if Queued) and execute one job idempotently."""
    job = db.get(ProcessingJob, job_id)
    if not job:
        return "Missing"
    doc = db.get(Document, job.document_id)
    now = _utcnow()
    job.status = "Processing"
    job.attempts += 1
    job.locked_at = now
    job.worker_id = worker_id
    job.failure_stage = None
    job.error_message = None
    if doc:
        doc.status = "Processing"
        doc.failure_stage = None
        doc.error_message = None
    db.commit()
    return _execute_claimed_job(db, job_id)


def _claim_next_job_id(session_factory: sessionmaker, worker_id: str) -> str | None:
    """Atomically claim one Queued job by transitioning it to Processing."""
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
            return None

        # Atomic conditional update so concurrent pollers never double-claim
        updated = (
            db.query(ProcessingJob)
            .filter(ProcessingJob.id == job.id, ProcessingJob.status == "Queued")
            .update(
                {
                    ProcessingJob.status: "Processing",
                    ProcessingJob.attempts: job.attempts + 1,
                    ProcessingJob.locked_at: now,
                    ProcessingJob.worker_id: worker_id,
                    ProcessingJob.failure_stage: None,
                    ProcessingJob.error_message: None,
                },
                synchronize_session=False,
            )
        )
        if updated == 0:
            db.rollback()
            return None

        db.query(Document).filter(Document.id == job.document_id).update(
            {
                Document.status: "Processing",
                Document.failure_stage: None,
                Document.error_message: None,
            },
            synchronize_session=False,
        )
        db.commit()
        return job.id
    finally:
        db.close()


def claim_and_process_next(session_factory: sessionmaker = SessionLocal, worker_id: str = "worker-1") -> bool:
    """Claim one Queued job and process it synchronously. Returns True if a job was processed."""
    job_id = _claim_next_job_id(session_factory, worker_id)
    if not job_id:
        return False

    db_run = session_factory()
    try:
        _execute_claimed_job(db_run, job_id)
        return True
    finally:
        db_run.close()


class BackgroundWorker:
    def __init__(
        self,
        session_factory: sessionmaker = SessionLocal,
        poll_interval: float = 0.4,
        max_workers: int = 3,
    ):
        self.session_factory = session_factory
        self.poll_interval = poll_interval
        self.max_workers = max_workers
        self.worker_id = f"worker-{uuid.uuid4().hex[:6]}"
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._active: set[Future] = set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        db = self.session_factory()
        try:
            recover_stale_jobs(db, stale_after_seconds=0)
        finally:
            db.close()

        self._stop_event.clear()
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="pd-job")
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="practice-desk-worker")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    def _run_job_in_pool(self, job_id: str) -> None:
        db_run = self.session_factory()
        try:
            _execute_claimed_job(db_run, job_id)
        finally:
            db_run.close()

    def _run_loop(self) -> None:
        last_watchdog = _utcnow()
        while not self._stop_event.is_set():
            try:
                self._active = {f for f in self._active if not f.done()}

                # Periodic stale-processing watchdog (every 15s, recover jobs stuck > 90s)
                if (_utcnow() - last_watchdog).total_seconds() >= 15:
                    last_watchdog = _utcnow()
                    db = self.session_factory()
                    try:
                        recover_stale_jobs(db, stale_after_seconds=90)
                    finally:
                        db.close()

                claimed_any = False
                while len(self._active) < self.max_workers and self._pool:
                    job_id = _claim_next_job_id(self.session_factory, worker_id=self.worker_id)
                    if not job_id:
                        break
                    claimed_any = True
                    fut = self._pool.submit(self._run_job_in_pool, job_id)
                    self._active.add(fut)

                if not claimed_any:
                    self._stop_event.wait(self.poll_interval)
            except Exception:
                self._stop_event.wait(self.poll_interval)
