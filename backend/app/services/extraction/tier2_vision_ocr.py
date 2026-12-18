import json
import logging
from pathlib import Path
import time
from PIL import Image, ImageOps

from app.config import settings
from app.services.extraction.tier1_digital import (
    ExtractedBlock,
    ExtractedTable,
    FlaggedRegion,
    PageExtractionResult,
)

logger = logging.getLogger(__name__)
_ocr_engine = None


def _get_ocr_engine():
    """Lazy-load RapidOCR so 512MB containers don't load ONNX Runtime when Gemini Vision is active."""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR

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


def normalize_image_orientation(
    src_path: Path, out_png_path: Path, detect_with_ocr: bool = True
) -> tuple[Path, list[str]]:
    """
    Apply EXIF transpose and optionally detect 90/270-degree rotated scans using RapidOCR.
    Saves the upright PNG to out_png_path.
    """
    warnings: list[str] = []
    out_png_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(src_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img).convert("RGB")
        if max(img.size) > 1600:
            img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        img.save(out_png_path, format="PNG")

        if not detect_with_ocr:
            return out_png_path, warnings

        ocr = _get_ocr_engine()
        res0, _ = ocr(str(out_png_path))
        horiz0, conf0 = _score_ocr_orientation(res0)
        total0 = len(res0) if res0 else 0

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


def _safe_bbox(raw_bbox) -> list[float]:
    """Normalize arbitrary/nested bbox shapes from Vision LLMs into [x0, y0, x1, y1] floats."""
    if not isinstance(raw_bbox, list) or not raw_bbox:
        return [0.0, 0.0, 1000.0, 1000.0]
    flat: list[float] = []
    for item in raw_bbox:
        if isinstance(item, (list, tuple)):
            for sub in item:
                try:
                    flat.append(float(sub))
                except (TypeError, ValueError):
                    pass
        else:
            try:
                flat.append(float(item))
            except (TypeError, ValueError):
                pass
    if len(flat) >= 4:
        return flat[:4]
    return [0.0, 0.0, 1000.0, 1000.0]


def _extract_with_gemini_vision(image_path: Path, page_number: int) -> tuple[PageExtractionResult | None, str | None]:
    if not settings.gemini_api_key:
        return None, None
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(timeout=25_000),
        )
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
        resp = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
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
                break
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if ("503" in msg or "429" in msg or "UNAVAILABLE" in msg) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
        if resp is None and last_exc is not None:
            raise last_exc
        data = json.loads(resp.text or "{}")
        if isinstance(data, list):
            data = data[0] if data and isinstance(data[0], dict) else {}
        if not isinstance(data, dict):
            data = {}

        tables = [
            ExtractedTable(
                headers=[str(h) for h in t.get("headers", [])] if isinstance(t.get("headers"), list) else [],
                rows=[
                    [str(c) for c in r]
                    for r in t.get("rows", [])
                    if isinstance(r, list)
                ]
                if isinstance(t.get("rows"), list)
                else [],
                bbox=_safe_bbox(t.get("bbox")),
            )
            for t in (data.get("tables") or [])
            if isinstance(t, dict)
        ]
        hw_notes = [
            ExtractedBlock(
                text=str(n.get("text", "")),
                bbox=_safe_bbox(n.get("bbox")),
                kind="handwritten",
            )
            for n in (data.get("handwritten_notes") or [])
            if isinstance(n, dict) and str(n.get("text", "")).strip()
        ]
        flagged = [
            FlaggedRegion(
                reason=str(f.get("reason", "Ambiguous or illegible region")),
                text_hint=str(f.get("text_hint", "")),
                bbox=_safe_bbox(f.get("bbox")),
            )
            for f in (data.get("flagged_regions") or [])
            if isinstance(f, dict)
        ]
        return (
            PageExtractionResult(
                page_number=page_number,
                extraction_method="vision_ocr",
                transcription=str(data.get("transcription", "")).strip(),
                blocks=[],
                tables=tables,
                handwritten_notes=hw_notes,
                flagged_regions=flagged,
                image_path=str(image_path),
            ),
            None,
        )
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {str(exc)[:180]}"
        logger.warning("Gemini Vision failed, falling back to RapidOCR: %s", err_msg)
        return None, err_msg


def extract_image_or_scanned_page(
    src_image_path: Path,
    out_png_path: Path,
    page_number: int,
) -> PageExtractionResult:
    """
    Tier 2 extraction for standalone images and scanned PDF pages.
    Uses Gemini Vision first when configured (avoiding ONNX RAM spike), with RapidOCR fallback.
    """
    use_gemini = bool(settings.gemini_api_key)
    upright_path, orient_warnings = normalize_image_orientation(
        src_image_path, out_png_path, detect_with_ocr=not use_gemini
    )

    vision_err: str | None = None
    if use_gemini:
        vision_res, vision_err = _extract_with_gemini_vision(upright_path, page_number)
        if vision_res is not None and vision_res.transcription:
            vision_res.warnings.extend(orient_warnings)
            return vision_res
        # In production (512MB free-tier containers), avoid loading RapidOCR/ONNX if Gemini Vision errored
        if settings.app_env == "production":
            raise RuntimeError(f"Gemini Vision extraction failed: {vision_err or 'empty transcription'}")
        # Local/dev fallback: run RapidOCR orientation detection before local OCR
        upright_path, orient_warnings = normalize_image_orientation(
            src_image_path, out_png_path, detect_with_ocr=True
        )

    # Local RapidOCR fallback
    ocr = _get_ocr_engine()
    ocr_res, _ = ocr(str(upright_path))
    with Image.open(upright_path) as im:
        width, height = im.size

    lines: list[str] = []
    blocks: list[ExtractedBlock] = []
    flagged: list[FlaggedRegion] = []

    if ocr_res:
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
    if vision_err:
        warnings.append(f"Gemini Vision fallback ({vision_err})")
    elif not settings.gemini_api_key:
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
