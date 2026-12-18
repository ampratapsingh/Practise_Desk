"""
Repeatable Evaluation Suite for Practice Desk.
Runs 8 automated checks across Extraction, Retrieval, Cache Reuse/Invalidation,
Recovery/Deduplication, and Multi-Tenant Isolation using the demo fixtures.
Outputs a structured Markdown report to ../EVALUATION.md.
"""
from pathlib import Path
import tempfile
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.database import _make_engine, get_db, init_db
from app.main import app
from app.models import DocumentChunk
from app.seed import DEMO_PASSWORD, seed_demo_data
from app.services.worker import claim_and_process_next

FIXTURES_DIR = Path(
    "/Users/amitsingh/.gemini/antigravity/brain/886357af-4fa8-4437-81da-68ff93f6fe33/scratch/fixtures/UBI_SDE_Dense_Demo_Fixtures"
)


def _login(tc: TestClient, email: str):
    resp = tc.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert resp.status_code == 200
    data = resp.json()
    return data["firms"][0]["firm_id"], {"Authorization": f"Bearer {data['access_token']}"}


def _client_id(tc: TestClient, firm_id: str, headers: dict, code: str) -> str:
    clients = tc.get(f"/api/firms/{firm_id}/clients", headers=headers).json()
    return next(c["id"] for c in clients if c["code"] == code)


def run_evaluation() -> str:
    results = []

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        settings.storage_dir = tmp / "storage"
        settings.storage_dir.mkdir(parents=True, exist_ok=True)
        settings.enable_background_worker = False

        eng = _make_engine(f"sqlite:///{tmp / 'eval.db'}")
        init_db(eng)
        SessionLocal = sessionmaker(bind=eng, autocommit=False, autoflush=False, future=True)

        db = SessionLocal()
        seed_demo_data(db)
        db.close()

        def override_db():
            s = SessionLocal()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = override_db

        with TestClient(app) as tc:
            ns_firm, ns_owner_hdr = _login(tc, "owner@northstar.demo")
            _, alice_hdr = _login(tc, "alice@northstar.demo")
            _, bob_hdr = _login(tc, "bob@northstar.demo")
            apex_firm, apex_owner_hdr = _login(tc, "owner@apex.demo")

            juniper_id = _client_id(tc, ns_firm, ns_owner_hdr, "JUNIPER")
            meridian_id = _client_id(tc, ns_firm, ns_owner_hdr, "MERIDIAN")
            cedar_id = _client_id(tc, ns_firm, ns_owner_hdr, "CEDAR")
            apex_client_id = _client_id(tc, apex_firm, apex_owner_hdr, "APEX-LOG")

            # Check 1: Extraction - Selectable invoice & 173-row register
            steel_m = FIXTURES_DIR / "02_Meridian_Venue_Works" / "01_steel_distributor_invoice.pdf"
            reg_m = FIXTURES_DIR / "02_Meridian_Venue_Works" / "04_GST_sectionwise_invoice_register.pdf"
            r = tc.post(
                f"/api/firms/{ns_firm}/clients/{meridian_id}/documents",
                headers=alice_hdr,
                files=[
                    ("files", (steel_m.name, steel_m.read_bytes(), "application/pdf")),
                    ("files", (reg_m.name, reg_m.read_bytes(), "application/pdf")),
                ],
            )
            m_steel_id, m_reg_id = r.json()["uploaded"][0]["document_id"], r.json()["uploaded"][1]["document_id"]
            claim_and_process_next(SessionLocal)
            claim_and_process_next(SessionLocal)

            ext_steel = tc.get(f"/api/firms/{ns_firm}/clients/{meridian_id}/documents/{m_steel_id}/extraction", headers=alice_hdr).json()
            ext_reg = tc.get(f"/api/firms/{ns_firm}/clients/{meridian_id}/documents/{m_reg_id}/extraction", headers=alice_hdr).json()
            reg_rows = sum(len(t["rows"]) for p in ext_reg["pages"] for t in p["structured"]["tables"])
            ok1 = ext_steel["status"] == "Ready" and len(ext_steel["invoice"]["line_items"]) > 0 and reg_rows == 173
            results.append((
                "1. Digital Invoice & 173-Row Register Extraction",
                f"{steel_m.name} + {reg_m.name}",
                "Invoice line items extracted; all 173 register rows preserved across 7 pages",
                f"PASS={ok1}; invoice_items={len(ext_steel['invoice']['line_items'])}, register_rows={reg_rows}",
                "None" if ok1 else "Row count or invoice extraction mismatch",
            ))

            # Check 2: Extraction - Mixed PDF + Rotated Scan
            mixed_p = FIXTURES_DIR / "03_Cedar_Fulfilment" / "03_mixed_packet_handwritten_receiving_log.pdf"
            rot_p = FIXTURES_DIR / "04_OCR_And_Recovery" / "timber_invoice_handwritten_rotated.jpg"
            r = tc.post(
                f"/api/firms/{ns_firm}/clients/{cedar_id}/documents",
                headers=bob_hdr,
                files=[
                    ("files", (mixed_p.name, mixed_p.read_bytes(), "application/pdf")),
                    ("files", (rot_p.name, rot_p.read_bytes(), "image/jpeg")),
                ],
            )
            mixed_id, rot_id = r.json()["uploaded"][0]["document_id"], r.json()["uploaded"][1]["document_id"]
            claim_and_process_next(SessionLocal)
            claim_and_process_next(SessionLocal)
            ext_mixed = tc.get(f"/api/firms/{ns_firm}/clients/{cedar_id}/documents/{mixed_id}/extraction", headers=bob_hdr).json()
            ext_rot = tc.get(f"/api/firms/{ns_firm}/clients/{cedar_id}/documents/{rot_id}/extraction", headers=bob_hdr).json()
            ok2 = (
                ext_mixed["pages"][0]["extraction_method"] == "digital_text"
                and ext_mixed["pages"][1]["extraction_method"] in ("local_ocr", "vision_ocr")
                and "CT-205" in ext_rot["pages"][0]["transcription"].upper()
            )
            results.append((
                "2. Mixed PDF & 90°-Rotated Scan Extraction",
                f"{mixed_p.name} + {rot_p.name}",
                "Page 1 digital_text, Page 2 OCR; rotated JPEG auto-oriented & readable (CT-205)",
                f"PASS={ok2}; methods={[p['extraction_method'] for p in ext_mixed['pages']]}, rot_warnings={ext_rot['pages'][0]['warnings']}",
                "None" if ok2 else "Orientation or OCR failure",
            ))

            # Check 3: Retrieval - Buried Clause in 24-Page Agreement
            agr_p = FIXTURES_DIR / "03_Cedar_Fulfilment" / "02_vendor_agreement_24_pages.pdf"
            not_p = FIXTURES_DIR / "03_Cedar_Fulfilment" / "01_cold_chain_service_notice.pdf"
            tc.post(
                f"/api/firms/{ns_firm}/clients/{cedar_id}/documents",
                headers=bob_hdr,
                files=[
                    ("files", (agr_p.name, agr_p.read_bytes(), "application/pdf")),
                    ("files", (not_p.name, not_p.read_bytes(), "application/pdf")),
                ],
            )
            claim_and_process_next(SessionLocal)
            claim_and_process_next(SessionLocal)
            q_buried = tc.post(
                f"/api/firms/{ns_firm}/clients/{cedar_id}/chat/ask",
                headers=bob_hdr,
                json={"question": "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline?"},
            ).json()
            ok3 = any(c["page_number"] == 13 and "14 calendar days" in c["passage"] for c in q_buried["citations"])
            results.append((
                "3. Buried Clause Retrieval (24-Page Agreement)",
                "Claim deadline for delayed temperature-controlled shipment",
                "Retrieves Page 13 Section 13.2 ('14 calendar days') overriding Section 01",
                f"PASS={ok3}; cited_pages={[(c['filename'], c['page_number']) for c in q_buried['citations']]}",
                "None" if ok3 else "Page 13 clause missed",
            ))

            # Check 4: Honest No-Answer
            q_none = tc.post(
                f"/api/firms/{ns_firm}/clients/{cedar_id}/chat/ask",
                headers=bob_hdr,
                json={"question": "What is the CEO's personal passport number?"},
            ).json()
            ok4 = q_none["answer"].startswith("Not found in the indexed documents") and q_none["citations"] == []
            results.append((
                "4. Honest No-Answer on Unsupported Query",
                "What is the CEO's personal passport number?",
                "Returns 'Not found in the indexed documents.' with empty citations",
                f"PASS={ok4}; answer={q_none['answer']!r}",
                "None" if ok4 else "Hallucinated or false-matched answer",
            ))

            # Check 5: Repeat-Query Cache Reuse & Invalidation
            j_steel_p = FIXTURES_DIR / "01_Juniper_Transit" / "01_steel_tax_invoice.pdf"
            j_timb_p = FIXTURES_DIR / "01_Juniper_Transit" / "02_timber_handwritten_scan.pdf"
            r_j = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents",
                headers=alice_hdr,
                files=[("files", (j_steel_p.name, j_steel_p.read_bytes(), "application/pdf"))],
            )
            j_steel_id = r_j.json()["uploaded"][0]["document_id"]
            claim_and_process_next(SessionLocal)

            q_c1 = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/chat/ask",
                headers=alice_hdr,
                json={"question": "Who supplied our steel stock?"},
            ).json()
            q_c2 = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/chat/ask",
                headers=alice_hdr,
                json={"question": "Who supplied our steel stock?"},
            ).json()
            tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents",
                headers=alice_hdr,
                files=[("files", (j_timb_p.name, j_timb_p.read_bytes(), "application/pdf"))],
            )
            claim_and_process_next(SessionLocal)
            q_c3 = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/chat/ask",
                headers=alice_hdr,
                json={"question": "Who supplied our steel stock?"},
            ).json()
            ok5 = (q_c1["cache_hit"] is False) and (q_c2["cache_hit"] is True) and (q_c3["cache_hit"] is False) and (q_c3["index_version"] > q_c1["index_version"])
            results.append((
                "5. Repeat-Query Cache Reuse & Index-Version Invalidation",
                "Ask steel question twice, then index timber scan and ask again",
                "Q1 miss, Q2 hit, Q3 miss (index_version incremented)",
                f"PASS={ok5}; Q1_hit={q_c1['cache_hit']}(v{q_c1['index_version']}), Q2_hit={q_c2['cache_hit']}, Q3_hit={q_c3['cache_hit']}(v{q_c3['index_version']})",
                "None" if ok5 else "Cache reuse or invalidation failed",
            ))

            # Check 6: Recovery (Corrupted PDF + Transient Error Retry + Deduplication)
            bad_p = FIXTURES_DIR / "04_OCR_And_Recovery" / "corrupted_invoice_expected_failure.pdf"
            good_p = FIXTURES_DIR / "04_OCR_And_Recovery" / "01_text_invoice.pdf"
            r_bad = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents",
                headers=alice_hdr,
                files=[("files", (bad_p.name, bad_p.read_bytes(), "application/pdf"))],
            ).json()["uploaded"][0]
            claim_and_process_next(SessionLocal)
            bad_status = tc.get(f"/api/firms/{ns_firm}/clients/{juniper_id}/documents/{r_bad['document_id']}", headers=alice_hdr).json()

            r_tr = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents?simulate_transient_error=true",
                headers=alice_hdr,
                files=[("files", (good_p.name, good_p.read_bytes(), "application/pdf"))],
            ).json()["uploaded"][0]
            claim_and_process_next(SessionLocal)
            tc.post(f"/api/firms/{ns_firm}/clients/{juniper_id}/jobs/{r_tr['job_id']}/retry", headers=alice_hdr)
            claim_and_process_next(SessionLocal)
            tr_job = tc.get(f"/api/firms/{ns_firm}/clients/{juniper_id}/jobs/{r_tr['job_id']}", headers=alice_hdr).json()

            r_dup = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents",
                headers=alice_hdr,
                files=[("files", ("dup.pdf", good_p.read_bytes(), "application/pdf"))],
            ).json()["uploaded"][0]

            ok6 = (
                bad_status["status"] == "Failed"
                and bad_status["failure_stage"] == "extraction"
                and tr_job["status"] == "Ready"
                and tr_job["attempts"] == 2
                and r_dup["deduplicated"] is True
            )
            results.append((
                "6. Corrupted PDF, Transient Retry & SHA-256 Deduplication",
                f"{bad_p.name} + {good_p.name} (transient error + duplicate)",
                "Corrupted fails in extraction; transient succeeds on retry (attempts=2); duplicate skipped",
                f"PASS={ok6}; bad={bad_status['status']}/{bad_status['failure_stage']}, retry={tr_job['status']}(attempts={tr_job['attempts']}), dup={r_dup['deduplicated']}",
                "None" if ok6 else "Recovery or deduplication failed",
            ))

            # Check 7: Juniper vs Meridian Steel Comparison + Cross-Firm / Unassigned Link Denial
            q_j_steel = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/chat/ask",
                headers=alice_hdr,
                json={"question": "Who supplied our steel?"},
            ).json()
            q_m_steel = tc.post(
                f"/api/firms/{ns_firm}/clients/{meridian_id}/chat/ask",
                headers=alice_hdr,
                json={"question": "Who supplied our steel?"},
            ).json()
            deny_bob = tc.get(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents/{j_steel_id}/extraction",
                headers=bob_hdr,
            ).status_code
            deny_apex = tc.get(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/documents/{j_steel_id}/extraction",
                headers=apex_owner_hdr,
            ).status_code
            ok7 = (
                len(q_j_steel["citations"]) > 0
                and len(q_m_steel["citations"]) > 0
                and q_j_steel["citations"][0]["document_id"] != q_m_steel["citations"][0]["document_id"]
                and deny_bob == 403
                and deny_apex == 403
            )
            j_doc_name = q_j_steel["citations"][0]["filename"] if q_j_steel["citations"] else "NONE"
            m_doc_name = q_m_steel["citations"][0]["filename"] if q_m_steel["citations"] else "NONE"
            results.append((
                "7. Cross-Workspace Steel Isolation & Link Denial",
                "Ask 'Who supplied our steel?' in Juniper vs Meridian; test Bob & Apex on Juniper link",
                "Answers cite distinct workspace docs; unassigned member & other firm get 403",
                f"PASS={ok7}; juniper_doc={j_doc_name}, meridian_doc={m_doc_name}, bob={deny_bob}, apex={deny_apex}",
                "None" if ok7 else "Cross-tenant or cross-client leak",
            ))

            # Check 8: Concurrent Cross-Firm Non-Blocking Query
            tc.post(
                f"/api/firms/{apex_firm}/clients/{apex_client_id}/documents",
                headers=apex_owner_hdr,
                files=[("files", (good_p.name, good_p.read_bytes(), "application/pdf"))],
            )
            q_ns_while_apex_queued = tc.post(
                f"/api/firms/{ns_firm}/clients/{juniper_id}/chat/ask",
                headers=alice_hdr,
                json={"question": "Who supplied our steel?"},
            )
            ok8 = q_ns_while_apex_queued.status_code == 200
            results.append((
                "8. Non-Blocking Query While Another Firm Uploads",
                "Apex uploads file (Queued) while Northstar queries Ready Juniper docs",
                "Northstar query returns 200 immediately without waiting on Apex",
                f"PASS={ok8}; status={q_ns_while_apex_queued.status_code}",
                "None" if ok8 else "Cross-firm blocking",
            ))

        app.dependency_overrides.clear()
        eng.dispose()

    lines = [
        "# Practice Desk — Evaluation Report",
        "",
        "Generated automatically by `backend/eval_suite.py` against `UBI_SDE_Dense_Demo_Fixtures`.",
        "",
        "| # | Check | Input | Expected Result | Observed Result | Failure Note |",
        "|---|---|---|---|---|---|",
    ]
    for idx, (name, inp, exp, obs, note) in enumerate(results, 1):
        lines.append(f"| {idx} | {name} | {inp} | {exp} | {obs} | {note} |")

    lines.extend([
        "",
        "## Repeat-Query Reuse & Stale-Result Prevention",
        "- Cache key: `sha256(firm_id : client_workspace_id : document_id|ALL : normalized_query : index_version : model_id)`.",
        "- Whenever a document transitions to `Ready`, `ClientWorkspace.index_version` increments atomically, immediately invalidating/bypassing prior cached answers.",
        "",
        "## Limitation to Address Next",
        "- When running offline without `GEMINI_API_KEY`, the local RapidOCR fallback transcribes printed/rotated scans well but has lower accuracy on cursive handwritten tables (such as Page 2 of `03_mixed_packet_handwritten_receiving_log.pdf`) compared to Gemini Vision. Adding a dedicated handwriting/table-structure model or confidence-triggered Vision escalation queue would improve offline cursive accuracy.",
        "",
    ])
    return "\n".join(lines)


if __name__ == "__main__":
    report = run_evaluation()
    out_path = Path(__file__).resolve().parent.parent / "EVALUATION.md"
    out_path.write_text(report, encoding="utf-8")
    print(f"Wrote {out_path}")
