from dataclasses import dataclass, field
from pathlib import Path
import fitz  # PyMuPDF
import pdfplumber


@dataclass
class ExtractedBlock:
    text: str
    bbox: list[float]  # Normalized [x0, y0, x1, y1] in 0..1000
    kind: str = "text"  # text | table | handwritten | flagged


@dataclass
class ExtractedTable:
    headers: list[str]
    rows: list[list[str]]
    bbox: list[float]  # Normalized [x0, y0, x1, y1] in 0..1000


@dataclass
class FlaggedRegion:
    reason: str
    bbox: list[float]  # Normalized [x0, y0, x1, y1] in 0..1000
    text_hint: str = ""


@dataclass
class PageExtractionResult:
    page_number: int
    extraction_method: str  # digital_text | vision_ocr | local_ocr | mixed
    transcription: str
    blocks: list[ExtractedBlock] = field(default_factory=list)
    tables: list[ExtractedTable] = field(default_factory=list)
    handwritten_notes: list[ExtractedBlock] = field(default_factory=list)
    flagged_regions: list[FlaggedRegion] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    image_path: str | None = None


def _norm_bbox(bbox: tuple[float, float, float, float], width: float, height: float) -> list[float]:
    if width <= 0 or height <= 0:
        return [0.0, 0.0, 1000.0, 1000.0]
    x0, y0, x1, y1 = bbox
    return [
        round(max(0.0, min(1000.0, (x0 / width) * 1000.0)), 1),
        round(max(0.0, min(1000.0, (y0 / height) * 1000.0)), 1),
        round(max(0.0, min(1000.0, (x1 / width) * 1000.0)), 1),
        round(max(0.0, min(1000.0, (y1 / height) * 1000.0)), 1),
    ]


def render_pdf_page_png(fitz_page: fitz.Page, out_path: Path, dpi: int = 150) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pix = fitz_page.get_pixmap(dpi=dpi)
    pix.save(str(out_path))
    return out_path


def extract_digital_pdf_page(
    fitz_page: fitz.Page,
    plumber_page: pdfplumber.page.Page,
    page_number: int,
    image_path: Path,
) -> tuple[PageExtractionResult, bool]:
    """
    Extract reading-order text, blocks, and tables from a digital PDF page.
    Returns (PageExtractionResult, needs_ocr).
    """
    width = float(fitz_page.rect.width)
    height = float(fitz_page.rect.height)

    raw_text = fitz_page.get_text("text", sort=True) or ""
    clean_text = raw_text.strip()

    # If selectable text is sparse and page has images, route to Tier 2 OCR/Vision
    has_images = len(fitz_page.get_images(full=True)) > 0
    if len(clean_text) < 40 and (has_images or len(clean_text) == 0):
        return (
            PageExtractionResult(
                page_number=page_number,
                extraction_method="local_ocr",
                transcription="",
                image_path=str(image_path),
            ),
            True,
        )

    blocks: list[ExtractedBlock] = []
    for b in fitz_page.get_text("blocks", sort=True):
        # b = (x0, y0, x1, y1, text, block_no, block_type)
        if len(b) >= 7 and b[6] == 0 and str(b[4]).strip():
            blocks.append(
                ExtractedBlock(
                    text=str(b[4]).strip(),
                    bbox=_norm_bbox((float(b[0]), float(b[1]), float(b[2]), float(b[3])), width, height),
                    kind="text",
                )
            )

    tables: list[ExtractedTable] = []
    try:
        found_tables = plumber_page.find_tables()
        for tbl in found_tables:
            extracted = tbl.extract()
            if not extracted:
                continue
            cleaned_rows = [
                [str(cell).replace("\n", " ").strip() if cell is not None else "" for cell in row]
                for row in extracted
            ]
            # Filter completely empty rows
            cleaned_rows = [r for r in cleaned_rows if any(c for c in r)]
            if not cleaned_rows:
                continue
            headers = cleaned_rows[0]
            rows = cleaned_rows[1:] if len(cleaned_rows) > 1 else []
            tables.append(
                ExtractedTable(
                    headers=headers,
                    rows=rows,
                    bbox=_norm_bbox(tbl.bbox, float(plumber_page.width), float(plumber_page.height)),
                )
            )
    except Exception:
        # Table extraction is best-effort; blocks still preserve reading order
        pass

    return (
        PageExtractionResult(
            page_number=page_number,
            extraction_method="digital_text",
            transcription=clean_text,
            blocks=blocks,
            tables=tables,
            image_path=str(image_path),
        ),
        False,
    )
