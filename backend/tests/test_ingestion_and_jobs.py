import fitz

from app.models import DocumentChunk, DocumentPage
from app.seed import DEMO_PASSWORD
from app.services.worker import claim_and_process_next


def _make_pdf_bytes(text_line: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text_line)
    data = doc.tobytes()
    doc.close()
    return data


MINIMAL_VALID_PDF = _make_pdf_bytes("Invoice INV-1001 Total INR 500.00")
MINIMAL_VALID_PDF_2 = _make_pdf_bytes("Invoice INV-1002 Total INR 900.00")

CORRUPTED_PDF = b"%PDF-1.4\nSynthetic truncated invoice for recovery testing.\n"


def _login_and_get_juniper(client, email: str = "alice@northstar.demo"):
    login = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD}).json()
    firm_id = login["firms"][0]["firm_id"]
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    clients = client.get(f"/api/firms/{firm_id}/clients", headers=headers).json()
    juniper_id = next(c["id"] for c in clients if c["code"] == "JUNIPER")
    return firm_id, juniper_id, headers


def test_upload_validation_rejects_unsupported_and_invalid_magic_bytes(client):
    firm_id, client_id, headers = _login_and_get_juniper(client)

    bad_ext = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents",
        headers=headers,
        files=[("files", ("notes.txt", b"hello world", "text/plain"))],
    )
    assert bad_ext.status_code == 415

    bad_magic = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents",
        headers=headers,
        files=[("files", ("fake.pdf", b"NOT A PDF", "application/pdf"))],
    )
    assert bad_magic.status_code == 400


def test_sha256_deduplication_and_same_filename_distinct_bytes(test_env):
    client, session_factory = test_env
    firm_id, client_id, headers = _login_and_get_juniper(client)

    # First upload
    r1 = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents",
        headers=headers,
        files=[("files", ("invoice.pdf", MINIMAL_VALID_PDF, "application/pdf"))],
    )
    assert r1.status_code == 202
    item1 = r1.json()["uploaded"][0]
    assert item1["deduplicated"] is False
    assert item1["status"] == "Queued"

    # Process it
    assert claim_and_process_next(session_factory) is True

    # Upload exact same bytes again (even with a different filename) -> deduplicated
    r2 = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents",
        headers=headers,
        files=[("files", ("invoice_copy.pdf", MINIMAL_VALID_PDF, "application/pdf"))],
    )
    assert r2.status_code == 202
    item2 = r2.json()["uploaded"][0]
    assert item2["deduplicated"] is True
    assert item2["document_id"] == item1["document_id"]

    # Upload different bytes with the SAME filename -> new document
    r3 = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents",
        headers=headers,
        files=[("files", ("invoice.pdf", MINIMAL_VALID_PDF_2, "application/pdf"))],
    )
    assert r3.status_code == 202
    item3 = r3.json()["uploaded"][0]
    assert item3["deduplicated"] is False
    assert item3["document_id"] != item1["document_id"]


def test_corrupted_pdf_fails_without_blocking_other_jobs(test_env):
    client, session_factory = test_env
    firm_id, client_id, headers = _login_and_get_juniper(client)

    resp = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents",
        headers=headers,
        files=[
            ("files", ("corrupted.pdf", CORRUPTED_PDF, "application/pdf")),
            ("files", ("good.pdf", MINIMAL_VALID_PDF, "application/pdf")),
        ],
    )
    assert resp.status_code == 202
    items = resp.json()["uploaded"]
    bad_id, good_id = items[0]["document_id"], items[1]["document_id"]

    # Process both queued jobs
    assert claim_and_process_next(session_factory) is True
    assert claim_and_process_next(session_factory) is True
    assert claim_and_process_next(session_factory) is False

    bad_doc = client.get(f"/api/firms/{firm_id}/clients/{client_id}/documents/{bad_id}", headers=headers).json()
    good_doc = client.get(f"/api/firms/{firm_id}/clients/{client_id}/documents/{good_id}", headers=headers).json()

    assert bad_doc["status"] == "Failed"
    assert bad_doc["failure_stage"] == "extraction"
    assert good_doc["status"] == "Ready"


def test_simulated_transient_error_and_idempotent_retry(test_env):
    client, session_factory = test_env
    firm_id, client_id, headers = _login_and_get_juniper(client)

    resp = client.post(
        f"/api/firms/{firm_id}/clients/{client_id}/documents?simulate_transient_error=true",
        headers=headers,
        files=[("files", ("transient.pdf", MINIMAL_VALID_PDF, "application/pdf"))],
    )
    assert resp.status_code == 202
    item = resp.json()["uploaded"][0]
    doc_id, job_id = item["document_id"], item["job_id"]

    # Attempt 1 fails in extraction
    assert claim_and_process_next(session_factory) is True
    job1 = client.get(f"/api/firms/{firm_id}/clients/{client_id}/jobs/{job_id}", headers=headers).json()
    assert job1["status"] == "Failed"
    assert job1["failure_stage"] == "extraction"
    assert job1["attempts"] == 1

    # Retry transitions to Queued
    retry_resp = client.post(f"/api/firms/{firm_id}/clients/{client_id}/jobs/{job_id}/retry", headers=headers)
    assert retry_resp.status_code == 200
    assert retry_resp.json()["status"] == "Queued"

    # Attempt 2 succeeds cleanly with no duplicate pages or chunks
    assert claim_and_process_next(session_factory) is True
    job2 = client.get(f"/api/firms/{firm_id}/clients/{client_id}/jobs/{job_id}", headers=headers).json()
    assert job2["status"] == "Ready"
    assert job2["attempts"] == 2

    db = session_factory()
    try:
        assert db.query(DocumentPage).filter(DocumentPage.document_id == doc_id).count() == 1
        assert db.query(DocumentChunk).filter(DocumentChunk.document_id == doc_id).count() == 1
    finally:
        db.close()
