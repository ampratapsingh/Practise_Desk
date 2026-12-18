# Practice Desk — Evaluation Report

Generated automatically by `backend/eval_suite.py` against `UBI_SDE_Dense_Demo_Fixtures`.

| # | Check | Input | Expected Result | Observed Result | Failure Note |
|---|---|---|---|---|---|
| 1 | 1. Digital Invoice & 173-Row Register Extraction | 01_steel_distributor_invoice.pdf + 04_GST_sectionwise_invoice_register.pdf | Invoice line items extracted; all 173 register rows preserved across 7 pages | PASS=True; invoice_items=27, register_rows=173 | None |
| 2 | 2. Mixed PDF & 90°-Rotated Scan Extraction | 03_mixed_packet_handwritten_receiving_log.pdf + timber_invoice_handwritten_rotated.jpg | Page 1 digital_text, Page 2 OCR; rotated JPEG auto-oriented & readable (CT-205) | PASS=True; methods=['digital_text', 'local_ocr'], rot_warnings=['Auto-rotated page by 270 degrees to upright orientation', 'Processed with local RapidOCR fallback (no external Vision API key configured)'] | None |
| 3 | 3. Buried Clause Retrieval (24-Page Agreement) | Claim deadline for delayed temperature-controlled shipment | Retrieves Page 13 Section 13.2 ('14 calendar days') overriding Section 01 | PASS=True; cited_pages=[('02_vendor_agreement_24_pages.pdf', 13), ('02_vendor_agreement_24_pages.pdf', 13), ('02_vendor_agreement_24_pages.pdf', 14), ('02_vendor_agreement_24_pages.pdf', 13), ('02_vendor_agreement_24_pages.pdf', 13), ('01_cold_chain_service_notice.pdf', 1)] | None |
| 4 | 4. Honest No-Answer on Unsupported Query | What is the CEO's personal passport number? | Returns 'Not found in the indexed documents.' with empty citations | PASS=True; answer='Not found in the indexed documents.' | None |
| 5 | 5. Repeat-Query Cache Reuse & Index-Version Invalidation | Ask steel question twice, then index timber scan and ask again | Q1 miss, Q2 hit, Q3 miss (index_version incremented) | PASS=True; Q1_hit=False(v2), Q2_hit=True, Q3_hit=False(v3) | None |
| 6 | 6. Corrupted PDF, Transient Retry & SHA-256 Deduplication | corrupted_invoice_expected_failure.pdf + 01_text_invoice.pdf (transient error + duplicate) | Corrupted fails in extraction; transient succeeds on retry (attempts=2); duplicate skipped | PASS=True; bad=Failed/extraction, retry=Ready(attempts=2), dup=True | None |
| 7 | 7. Cross-Workspace Steel Isolation & Link Denial | Ask 'Who supplied our steel?' in Juniper vs Meridian; test Bob & Apex on Juniper link | Answers cite distinct workspace docs; unassigned member & other firm get 403 | PASS=True; juniper_doc=01_steel_tax_invoice.pdf, meridian_doc=01_steel_distributor_invoice.pdf, bob=403, apex=403 | None |
| 8 | 8. Non-Blocking Query While Another Firm Uploads | Apex uploads file (Queued) while Northstar queries Ready Juniper docs | Northstar query returns 200 immediately without waiting on Apex | PASS=True; status=200 | None |

## Repeat-Query Reuse & Stale-Result Prevention
- Cache key: `sha256(firm_id : client_workspace_id : document_id|ALL : normalized_query : index_version : model_id)`.
- Whenever a document transitions to `Ready`, `ClientWorkspace.index_version` increments atomically, immediately invalidating/bypassing prior cached answers.

## Limitation to Address Next
- When running offline without `GEMINI_API_KEY`, the local RapidOCR fallback transcribes printed/rotated scans well but has lower accuracy on cursive handwritten tables (such as Page 2 of `03_mixed_packet_handwritten_receiving_log.pdf`) compared to Gemini Vision. Adding a dedicated handwriting/table-structure model or confidence-triggered Vision escalation queue would improve offline cursive accuracy.
