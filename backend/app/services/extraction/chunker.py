from dataclasses import dataclass
import json
import re

from app.services.extraction.tier1_digital import PageExtractionResult


@dataclass
class ChunkDraft:
    page_number: int
    chunk_index: int
    section_title: str
    content: str
    bbox_json: str | None
    text_anchor: str | None


_MAIN_HEADING_RE = re.compile(r"^\d{2}\.\s+.+")
_SUB_HEADING_RE = re.compile(r"^\d{1,2}\.\d{1,2}\s+.+")
_UPPER_HEADING_RE = re.compile(r"^[A-Z][A-Z0-9\s/&\-]{4,60}$")


def build_chunks_for_pages(doc_filename: str, pages: list[PageExtractionResult]) -> list[ChunkDraft]:
    """
    Build clause-level and table-header-preserving chunks with page numbers and bounding boxes.
    """
    drafts: list[ChunkDraft] = []
    chunk_idx = 0
    main_section = doc_filename
    sub_section = ""

    def _current_section() -> str:
        if sub_section:
            return f"{main_section} > {sub_section}"
        return main_section

    for p in pages:
        # 1. Index blocks (if available) or fallback to transcription paragraphs
        if p.blocks:
            for b in p.blocks:
                lines = [ln.strip() for ln in b.text.splitlines() if ln.strip()]
                if not lines:
                    continue
                first = lines[0]
                if len(first) <= 100:
                    if _MAIN_HEADING_RE.match(first):
                        main_section = first
                        sub_section = ""
                    elif _SUB_HEADING_RE.match(first):
                        sub_section = first
                    elif _UPPER_HEADING_RE.match(first):
                        main_section = first
                        sub_section = ""

                current_section = _current_section()

                # Normalize soft line wraps in prose blocks for clean phrase matching and display
                text_val = re.sub(r"\s*\n\s*", " ", b.text).strip()
                if len(text_val) <= 700:
                    drafts.append(
                        ChunkDraft(
                            page_number=p.page_number,
                            chunk_index=chunk_idx,
                            section_title=current_section,
                            content=text_val,
                            bbox_json=json.dumps(b.bbox),
                            text_anchor=text_val[:120],
                        )
                    )
                    chunk_idx += 1
                else:
                    for i in range(0, len(text_val), 600):
                        part = text_val[i : i + 650].strip()
                        if part:
                            drafts.append(
                                ChunkDraft(
                                    page_number=p.page_number,
                                    chunk_index=chunk_idx,
                                    section_title=current_section,
                                    content=part,
                                    bbox_json=json.dumps(b.bbox),
                                    text_anchor=part[:120],
                                )
                            )
                            chunk_idx += 1
        elif p.transcription.strip():
            # Split transcription by double newlines or every ~600 chars
            paragraphs = [para.strip() for para in re.split(r"\n\s*\n", p.transcription) if para.strip()]
            for para in paragraphs:
                first_line = para.splitlines()[0].strip()
                if len(first_line) <= 100:
                    if _MAIN_HEADING_RE.match(first_line):
                        main_section = first_line
                        sub_section = ""
                    elif _SUB_HEADING_RE.match(first_line):
                        sub_section = first_line
                    elif _UPPER_HEADING_RE.match(first_line):
                        main_section = first_line
                        sub_section = ""
                current_section = _current_section()
                drafts.append(
                    ChunkDraft(
                        page_number=p.page_number,
                        chunk_index=chunk_idx,
                        section_title=current_section,
                        content=para,
                        bbox_json=None,
                        text_anchor=para[:120],
                    )
                )
                chunk_idx += 1

        # 2. Index tables with repeated headers in groups of 15 rows
        current_section = _current_section()
        for tbl in p.tables:
            header_line = " | ".join(tbl.headers)
            for start in range(0, max(1, len(tbl.rows)), 15):
                batch_rows = tbl.rows[start : start + 15]
                row_lines = [" | ".join(r) for r in batch_rows]
                content = f"Table ({header_line}):\n" + "\n".join(row_lines)
                drafts.append(
                    ChunkDraft(
                        page_number=p.page_number,
                        chunk_index=chunk_idx,
                        section_title=f"{current_section} [Table]",
                        content=content,
                        bbox_json=json.dumps(tbl.bbox),
                        text_anchor=row_lines[0][:120] if row_lines else header_line[:120],
                    )
                )
                chunk_idx += 1

        # 3. Index handwritten notes explicitly
        for hw in p.handwritten_notes:
            drafts.append(
                ChunkDraft(
                    page_number=p.page_number,
                    chunk_index=chunk_idx,
                    section_title=f"{current_section} [Handwritten Note]",
                    content=f"Handwritten note: {hw.text}",
                    bbox_json=json.dumps(hw.bbox),
                    text_anchor=hw.text[:120],
                )
            )
            chunk_idx += 1

    return drafts
