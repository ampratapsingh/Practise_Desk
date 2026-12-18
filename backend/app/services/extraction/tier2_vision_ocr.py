import json
from pathlib import Path
from PIL import Image, ImageOps
from rapidocr_onnxruntime import RapidOCR

from app.config import settings
from app.services.extraction.tier1_digital import (
    ExtractedBlock,
    ExtractedTable,
    FlaggedRegion,
    PageExtractionResult,
)

_ocr_engine: RapidOCR | None = None


def _get_ocr_engine() -> RapidOCR:
    global _ocr_engine
    if _ocr_engine is None:
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _score_ocr_orientation(ocr_result) -> tuple[int, float]:
    """Return (horizontal_box_count, avg_confidence) for an OCR pass."""
    if not ocr_result:
        return (0, 0.0)
    horiz = 0
    confs = []
    for item in ocr_result:
        box, _text, conf = item[0], item[1], float(item[2])
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        w = max(xs) - min(xs)
        h = max(ys) - min(ys)
        if w >= h * 0.9:
            horiz += 1
        confs.append(conf)
    avg_conf = sum(confs) / len(confs) if confs else 0.0
    return (horiz, avg_conf)


def normalize_image_orientation(src_path: Path, out_png_path: Path) -> tuple[Path, list[str]]:
    """
    Apply EXIF transpose and detect 90/270-degree rotated scans using RapidOCR box geometry.
    Saves the upright PNG to out_png_path.
    """
    warnings: list[str] = []
    out_png_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img).convert("RGB")

        # Downscale very large images for faster OCR orientation check
        ocr = _get_ocr_engine()
        img.save(out_png_path, format="PNG")
        res0, _ = ocr(str(out_png_path))
        horiz0, conf0 = _score_ocr_orientation(res0)
        total0 = len(res0) if res0 else 0

        # If many boxes are vertical (height > width) or very few horizontal boxes found, check 90 & 270
        if total0 == 0 or horiz0 < max(2, int(total0 * 0.6)):
            best_angle = 0
            best_score = (horiz0, conf0)
            best_img = img
            for angle in (90, 270, 180):
                rotated = img.rotate(angle, expand=True)
                tmp_path = out_png_path.with_suffix(f".rot{angle}.png")
                rotated.save(tmp_path, format="PNG")
                res_r, _ = ocr(str(tmp_path))
                tmp_path.unlink(missing_ok=True)
                score_r = _score_ocr_orientation(res_r)
                if score_r[0] > best_score[0] or (score_r[0] == best_score[0] and score_r[1] > best_score[1] + 0.05):
                    best_score = score_r
                    best_angle = angle
                    best_img = rotated

            if best_angle != 0:
                best_img.save(out_png_path, format="PNG")
                warnings.append(f"Auto-rotated page by {best_angle} degrees to upright orientation")

    return out_png_path, warnings


def _extract_with_gemini_vision(image_path: Path, page_number: int) -> PageExtractionResult | None:
    if not settings.gemini_api_key:
        return None
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=settings.gemini_api_key)
        prompt = (
            "You are a forensic accounting document extractor. Transcribe this page in reading order.\n"
            "Return ONLY valid JSON matching this schema:\n"
            "{\n"
            '  "transcription": "full page text in reading order",\n'
            '  "tables": [{"headers": ["..."], "rows": [["..."]], "bbox": [x0, y0, x1, y1]}],\n'
            '  "handwritten_notes": [{"text": "...", "bbox": [x0, y0, x1, y1]}],\n'
            '  "flagged_regions": [{"reason": "illegible/struck-out/ambiguous", "text_hint": "...", "bbox": [x0, y0, x1, y1]}]\n'
            "}\n"
            "Rules:\n"
            "- Coordinates are normalized 0..1000 [x0, y0, x1, y1].\n"
            "- Preserve column order and table headers.\n"
            "- Transcribe legible handwritten notes into handwritten_notes AND include them in transcription.\n"
            "- If any mark, number, or handwriting is struck out, smudged, or illegible, DO NOT GUESS; put it in flagged_regions."
        )
        img_bytes = image_path.read_bytes()
        resp = client.models.generate_content(
            model=settings.gemini_model,
            contents=[
                types.Part.from_bytes(data=img_bytes, mime_type="image/png"),
                prompt,
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.0,
            ),
        )
        data = json.loads(resp.text or "{}")
        tables = [
            ExtractedTable(
                headers=[str(h) for h in t.get("headers", [])],
                rows=[[str(c) for c in r] for r in t.get("rows", [])],
                bbox=[float(v) for v in t.get("bbox", [0, 0, 1000, 1000])[:4]],
            )
            for t in data.get("tables", [])
        ]
        hw_notes = [
            ExtractedBlock(
                text=str(n.get("text", "")),
                bbox=[float(v) for v in n.get("bbox", [0, 0, 1000, 1000])[:4]],
                kind="handwritten",
            )
            for n in data.get("handwritten_notes", [])
            if str(n.get("text", "")).strip()
        ]
        flagged = [
            FlaggedRegion(
                reason=str(f.get("reason", "Ambiguous or illegible region")),
                text_hint=str(f.get("text_hint", "")),
                bbox=[float(v) for v in f.get("bbox", [0, 0, 1000, 1000])[:4]],
            )
            for f in data.get("flagged_regions", [])
        ]
        return PageExtractionResult(
            page_number=page_number,
            extraction_method="vision_ocr",
            transcription=str(data.get("transcription", "")).strip(),
            blocks=[],
            tables=tables,
            handwritten_notes=hw_notes,
            flagged_regions=flagged,
            image_path=str(image_path),
        )
    except Exception:
        return None


def extract_image_or_scanned_page(
    src_image_path: Path,
    out_png_path: Path,
    page_number: int,
) -> PageExtractionResult:
    """
    Tier 2 extraction for standalone images and scanned PDF pages.
    Normalizes orientation first, then uses Gemini Vision (if configured) or RapidOCR fallback.
    """
    upright_path, orient_warnings = normalize_image_orientation(src_image_path, out_png_path)

    vision_res = _extract_with_gemini_vision(upright_path, page_number)
    if vision_res is not None and vision_res.transcription:
        vision_res.warnings.extend(orient_warnings)
        return vision_res

    # Local RapidOCR fallback
    ocr = _get_ocr_engine()
    ocr_res, _ = ocr(str(upright_path))
    with Image.open(upright_path) as im:
        width, height = im.size

    lines: list[str] = []
    blocks: list[ExtractedBlock] = []
    flagged: list[FlaggedRegion] = []

    if ocr_res:
        # Sort top-to-bottom, then left-to-right
        sorted_items = sorted(ocr_res, key=lambda item: (min(p[1] for p in item[0]), min(p[0] for p in item[0])))
        for item in sorted_items:
            box, text, conf = item[0], str(item[1]).strip(), float(item[2])
            if not text:
                continue
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            norm = [
                round(max(0.0, min(1000.0, (min(xs) / width) * 1000.0)), 1),
                round(max(0.0, min(1000.0, (min(ys) / height) * 1000.0)), 1),
                round(max(0.0, min(1000.0, (max(xs) / width) * 1000.0)), 1),
                round(max(0.0, min(1000.0, (max(ys) / height) * 1000.0)), 1),
            ]
            lines.append(text)
            if conf < 0.65:
                flagged.append(
                    FlaggedRegion(
                        reason=f"Low OCR confidence ({conf:.2f}) — review required",
                        bbox=norm,
                        text_hint=text,
                    )
                )
                blocks.append(ExtractedBlock(text=text, bbox=norm, kind="flagged"))
            else:
                blocks.append(ExtractedBlock(text=text, bbox=norm, kind="text"))

    warnings = list(orient_warnings)
    if not settings.gemini_api_key:
        warnings.append("Processed with local RapidOCR fallback (no external Vision API key configured)")

    return PageExtractionResult(
        page_number=page_number,
        extraction_method="local_ocr",
        transcription="\n".join(lines),
        blocks=blocks,
        tables=[],
        handwritten_notes=[],
        flagged_regions=flagged,
        warnings=warnings,
        image_path=str(upright_path),
    )
