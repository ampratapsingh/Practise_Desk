from dataclasses import asdict
import json
from pathlib import Path
from typing import Literal
import fitz  # PyMuPDF
import pdfplumber
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Document, DocumentChunk, DocumentPage, ExtractedInvoice
from app.services.extraction.chunker import build_chunks_for_pages
from app.services.extraction.invoice_parser import parse_invoice_from_pages
from app.services.extraction.tier1_digital import (
    PageExtractionResult,
    extract_digital_pdf_page,
    render_pdf_page_png,
)
from app.services.extraction.tier2_vision_ocr import extract_image_or_scanned_page


class StageError(Exception):
    """Error raised with an explicit pipeline stage ('extraction' | 'indexing')."""

    def __init__(self, stage: Literal["extraction", "indexing"], message: str):
        super().__init__(message)
        self.stage = stage
        self.message = message


def process_document_pipeline(db: Session, doc: Document) -> int:
    """
    Full Tier 1 + Tier 2 extraction, invoice parsing, and FTS5 indexing pipeline.
    Performs all heavy/network extraction in memory before opening a DB write transaction.
    """
    file_path = Path(doc.storage_path)
    if not file_path.exists():
        raise StageError("extraction", f"Stored file missing at {file_path}")

    pages_dir = file_path.parent / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    extracted_pages: list[PageExtractionResult] = []

    # --- EXTRACTION STAGE (purely in-memory + filesystem; no DB write lock held) ---
    try:
        if doc.mime_type == "application/pdf":
            try:
                fitz_doc = fitz.open(str(file_path))
                plumber_doc = pdfplumber.open(str(file_path))
            except Exception as exc:
                raise StageError("extraction", f"Failed to open PDF: {exc}") from exc

            try:
                if fitz_doc.page_count == 0:
                    raise StageError("extraction", "PDF has 0 pages")

                for idx in range(fitz_doc.page_count):
                    page_num = idx + 1
                    f_page = fitz_doc[idx]
                    p_page = plumber_doc.pages[idx]
                    png_path = pages_dir / f"page_{page_num}.png"
                    render_pdf_page_png(f_page, png_path, dpi=150)

                    page_res, needs_ocr = extract_digital_pdf_page(f_page, p_page, page_num, png_path)
                    if needs_ocr:
                        page_res = extract_image_or_scanned_page(png_path, png_path, page_num)
                    extracted_pages.append(page_res)
            finally:
                fitz_doc.close()
                plumber_doc.close()
        else:
            png_path = pages_dir / "page_1.png"
            page_res = extract_image_or_scanned_page(file_path, png_path, page_number=1)
            extracted_pages.append(page_res)

    except StageError:
        raise
    except Exception as exc:
        raise StageError("extraction", f"Extraction failed: {exc}") from exc

    parsed_inv = parse_invoice_from_pages(doc.id, extracted_pages)
    drafts = build_chunks_for_pages(doc.filename, extracted_pages)

    # --- PERSIST + INDEX STAGE (fast millisecond DB write transaction) ---
    for p in extracted_pages:
        structured_payload = {
            "blocks": [asdict(b) for b in p.blocks],
            "tables": [asdict(t) for t in p.tables],
            "handwritten_notes": [asdict(h) for h in p.handwritten_notes],
        }
        db.add(
            DocumentPage(
                document_id=doc.id,
                firm_id=doc.firm_id,
                client_workspace_id=doc.client_workspace_id,
                page_number=p.page_number,
                extraction_method=p.extraction_method,
                transcription=p.transcription,
                structured_json=json.dumps(structured_payload),
                warnings_json=json.dumps(p.warnings),
                flagged_regions_json=json.dumps([asdict(f) for f in p.flagged_regions]),
                image_path=p.image_path,
            )
        )

    if parsed_inv:
        db.add(
            ExtractedInvoice(
                document_id=doc.id,
                firm_id=doc.firm_id,
                client_workspace_id=doc.client_workspace_id,
                vendor=parsed_inv.vendor,
                invoice_number=parsed_inv.invoice_number,
                invoice_date=parsed_inv.invoice_date,
                currency=parsed_inv.currency,
                displayed_total=parsed_inv.displayed_total,
                computed_total=parsed_inv.computed_total,
                has_total_mismatch=parsed_inv.has_total_mismatch,
                line_items_json=json.dumps([asdict(li) for li in parsed_inv.line_items]),
                citations_json=json.dumps(parsed_inv.citations),
                warnings_json=json.dumps(parsed_inv.warnings),
            )
        )
    db.flush()

    try:
        for d in drafts:
            chunk = DocumentChunk(
                document_id=doc.id,
                firm_id=doc.firm_id,
                client_workspace_id=doc.client_workspace_id,
                page_number=d.page_number,
                chunk_index=d.chunk_index,
                section_title=d.section_title[:512],
                content=d.content,
                bbox_json=d.bbox_json,
                text_anchor=d.text_anchor[:256] if d.text_anchor else None,
            )
            db.add(chunk)
            db.flush()

            if db.bind and db.bind.dialect.name == "sqlite":
                db.execute(
                    text(
                        """
                        INSERT INTO chunks_fts (chunk_id, firm_id, client_workspace_id, document_id, page_number, section_title, content)
                        VALUES (:chunk_id, :firm_id, :client_workspace_id, :document_id, :page_number, :section_title, :content)
                        """
                    ),
                    {
                        "chunk_id": chunk.id,
                        "firm_id": doc.firm_id,
                        "client_workspace_id": doc.client_workspace_id,
                        "document_id": doc.id,
                        "page_number": d.page_number,
                        "section_title": d.section_title[:512],
                        "content": d.content,
                    },
                )
    except Exception as exc:
        raise StageError("indexing", f"Failed to index document chunks: {exc}") from exc

    return len(extracted_pages)
