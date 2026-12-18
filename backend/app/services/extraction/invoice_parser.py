from dataclasses import dataclass, field
import re
from typing import Any

from app.services.extraction.tier1_digital import PageExtractionResult


@dataclass
class InvoiceLineItem:
    description: str
    quantity: float | None
    unit_price: float | None
    amount: float | None
    page_number: int
    bbox: list[float] | None = None


@dataclass
class ParsedInvoice:
    vendor: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None
    currency: str | None = None
    displayed_total: float | None = None
    computed_total: float | None = None
    has_total_mismatch: bool = False
    line_items: list[InvoiceLineItem] = field(default_factory=list)
    citations: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _parse_number(raw: str | None) -> float | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s or s in ("-", "—", "N/A", "NA"):
        return None
    # Extract first number (supporting commas and optional leading minus)
    cleaned = re.sub(r"[^0-9.\-]", "", s.replace(",", ""))
    if not cleaned or cleaned in ("-", ".", "-."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_qty(raw: str | None) -> float | None:
    if raw is None:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)", str(raw).replace(",", ""))
    return float(m.group(1)) if m else None


def _find_anchor_citation(pages: list[PageExtractionResult], doc_id: str, needle: str | None) -> dict | None:
    if not needle:
        return None
    low = needle.lower()
    for p in pages:
        for b in p.blocks:
            if low in b.text.lower():
                return {
                    "document_id": doc_id,
                    "page_number": p.page_number,
                    "text_anchor": needle,
                    "bbox": b.bbox,
                }
        if low in p.transcription.lower():
            return {
                "document_id": doc_id,
                "page_number": p.page_number,
                "text_anchor": needle,
                "bbox": None,
            }
    return None


def parse_invoice_from_pages(doc_id: str, pages: list[PageExtractionResult]) -> ParsedInvoice | None:
    """
    Extract structured invoice fields and line items from extracted pages.
    Preserves missing values as None (distinct from 0) and flags total mismatches.
    """
    full_text = "\n".join(p.transcription for p in pages)
    if not re.search(r"\b(tax\s+invoice|invoice|credit\s+note|delivery\s+challan)\b", full_text, re.I):
        return None

    inv = ParsedInvoice()

    # Currency
    if re.search(r"\bINR\b|₹", full_text):
        inv.currency = "INR"
    elif re.search(r"\bUSD\b|\$", full_text):
        inv.currency = "USD"
    elif re.search(r"\bEUR\b|€", full_text):
        inv.currency = "EUR"

    # Vendor (Legal name: ...)
    m_vendor = re.search(r"Legal\s+name\s*:\s*(.+)", full_text, re.I)
    if m_vendor:
        inv.vendor = m_vendor.group(1).strip().splitlines()[0].strip()

    # Invoice / Document number
    m_docno = re.search(r"(?:Document\s+no\.?|Invoice\s+no\.?|Credit\s+note\s+no\.?)\s*:\s*([A-Z0-9\-/]+)", full_text, re.I)
    if m_docno:
        inv.invoice_number = m_docno.group(1).strip()

    # Date
    m_date = re.search(r"\b(\d{2}\s+[A-Z]{3,9}\s+\d{4}|\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})\b", full_text, re.I)
    if m_date:
        inv.invoice_date = m_date.group(1).strip()

    # Displayed total
    m_total = re.search(
        r"(?:Amount\s+due\s+as\s+printed|Grand\s+total|Total\s+amount\s+due|Invoice\s+total|Net\s+credit\s+total)\s*[:\s]+(?:INR|USD|EUR|₹|\$)?\s*([\-0-9,]+\.\d{2})",
        full_text,
        re.I,
    )
    if m_total:
        inv.displayed_total = _parse_number(m_total.group(1))

    # Line items from tables
    for p in pages:
        for tbl in p.tables:
            headers_low = [h.lower() for h in tbl.headers]
            # Check if this table is a line-item table
            has_desc = any("desc" in h or "item" in h or "goods" in h for h in headers_low)
            if not has_desc:
                continue

            idx_desc = next((i for i, h in enumerate(headers_low) if "desc" in h or "item" in h or "goods" in h), None)
            idx_qty = next((i for i, h in enumerate(headers_low) if "qty" in h or "quantity" in h), None)
            idx_rate = next((i for i, h in enumerate(headers_low) if "rate" in h or "unit" in h or "price" in h), None)
            idx_amt = next(
                (i for i, h in enumerate(headers_low) if "taxable" in h or "amount" in h or "total" in h),
                None,
            )

            for row in tbl.rows:
                if idx_desc is None or idx_desc >= len(row):
                    continue
                desc = row[idx_desc].strip()
                if not desc:
                    continue
                qty = _parse_qty(row[idx_qty]) if idx_qty is not None and idx_qty < len(row) else None
                rate = _parse_number(row[idx_rate]) if idx_rate is not None and idx_rate < len(row) else None
                amt = _parse_number(row[idx_amt]) if idx_amt is not None and idx_amt < len(row) else None
                inv.line_items.append(
                    InvoiceLineItem(
                        description=desc,
                        quantity=qty,
                        unit_price=rate,
                        amount=amt,
                        page_number=p.page_number,
                        bbox=tbl.bbox,
                    )
                )

    # Compute line-item sum (if amounts exist)
    amounts = [li.amount for li in inv.line_items if li.amount is not None]
    if amounts:
        # Check if tax is also printed in summary (e.g., IGST on taxable rows)
        m_tax = re.search(r"(?:IGST|CGST|SGST|Total\s+tax)[^\d\n]*([0-9,]+\.\d{2})", full_text, re.I)
        tax_val = _parse_number(m_tax.group(1)) if m_tax else 0.0
        inv.computed_total = round(sum(amounts) + (tax_val or 0.0), 2)

        if inv.displayed_total is not None and abs(inv.displayed_total - inv.computed_total) > 0.05:
            inv.has_total_mismatch = True
            inv.warnings.append(
                f"Reconciliation mismatch: displayed total ({inv.displayed_total:.2f}) "
                f"differs from computed line-item + tax total ({inv.computed_total:.2f})."
            )

    # Citations
    for key, val in [
        ("vendor", inv.vendor),
        ("invoice_number", inv.invoice_number),
        ("invoice_date", inv.invoice_date),
        ("displayed_total", f"{inv.displayed_total:,.2f}" if inv.displayed_total is not None else None),
    ]:
        cit = _find_anchor_citation(pages, doc_id, val)
        if cit:
            inv.citations[key] = cit

    return inv
