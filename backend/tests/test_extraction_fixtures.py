from pathlib import Path
import pytest

from app.seed import DEMO_PASSWORD
from app.services.worker import claim_and_process_next

FIXTURES_DIR = Path(
    "/Users/amitsingh/.gemini/antigravity/brain/886357af-4fa8-4437-81da-68ff93f6fe33/scratch/fixtures/UBI_SDE_Dense_Demo_Fixtures"
)


def _login_and_get_workspace(client, code: str, email: str = "owner@northstar.demo"):
    login = client.post("/api/auth/login", json={"email": email, "password": DEMO_PASSWORD}).json()
    firm_id = login["firms"][0]["firm_id"]
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    clients = client.get(f"/api/firms/{firm_id}/clients", headers=headers).json()
    ws_id = next(c["id"] for c in clients if c["code"] == code)
    return firm_id, ws_id, headers


def test_digital_invoice_and_dense_register_extraction(test_env):
    if not FIXTURES_DIR.exists():
        pytest.skip("Demo fixtures directory not present")

    client, session_factory = test_env
    firm_id, meridian_id, headers = _login_and_get_workspace(client, "MERIDIAN")

    steel_pdf = FIXTURES_DIR / "02_Meridian_Venue_Works" / "01_steel_distributor_invoice.pdf"
    register_pdf = FIXTURES_DIR / "02_Meridian_Venue_Works" / "04_GST_sectionwise_invoice_register.pdf"

    resp = client.post(
        f"/api/firms/{firm_id}/clients/{meridian_id}/documents",
        headers=headers,
        files=[
            ("files", (steel_pdf.name, steel_pdf.read_bytes(), "application/pdf")),
            ("files", (register_pdf.name, register_pdf.read_bytes(), "application/pdf")),
        ],
    )
    assert resp.status_code == 202
    steel_id = resp.json()["uploaded"][0]["document_id"]
    reg_id = resp.json()["uploaded"][1]["document_id"]

    assert claim_and_process_next(session_factory) is True
    assert claim_and_process_next(session_factory) is True

    # Inspect steel invoice
    steel_ext = client.get(
        f"/api/firms/{firm_id}/clients/{meridian_id}/documents/{steel_id}/extraction",
        headers=headers,
    )
    assert steel_ext.status_code == 200
    s_data = steel_ext.json()
    assert s_data["status"] == "Ready"
    assert s_data["page_count"] >= 1
    assert s_data["invoice"] is not None
    assert s_data["invoice"]["currency"] == "INR"
    assert len(s_data["invoice"]["line_items"]) > 0

    # Verify page image and bbox highlight endpoint work
    img_resp = client.get(
        f"/api/firms/{firm_id}/clients/{meridian_id}/documents/{steel_id}/pages/1/image?bbox=50,50,400,200",
        headers=headers,
    )
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"] == "image/png"

    # Verify JSON export works
    exp_resp = client.get(
        f"/api/firms/{firm_id}/clients/{meridian_id}/documents/{steel_id}/export",
        headers=headers,
    )
    assert exp_resp.status_code == 200

    # Inspect 173-row register
    reg_ext = client.get(
        f"/api/firms/{firm_id}/clients/{meridian_id}/documents/{reg_id}/extraction",
        headers=headers,
    ).json()
    assert reg_ext["status"] == "Ready"
    assert reg_ext["page_count"] == 7
    total_rows = sum(len(tbl["rows"]) for p in reg_ext["pages"] for tbl in p["structured"]["tables"])
    assert total_rows == 173


def test_mixed_pdf_rotated_image_and_corrupted_fixture(test_env):
    if not FIXTURES_DIR.exists():
        pytest.skip("Demo fixtures directory not present")

    client, session_factory = test_env
    firm_id, cedar_id, headers = _login_and_get_workspace(client, "CEDAR")

    mixed_pdf = FIXTURES_DIR / "03_Cedar_Fulfilment" / "03_mixed_packet_handwritten_receiving_log.pdf"
    rotated_jpg = FIXTURES_DIR / "04_OCR_And_Recovery" / "timber_invoice_handwritten_rotated.jpg"
    corrupted_pdf = FIXTURES_DIR / "04_OCR_And_Recovery" / "corrupted_invoice_expected_failure.pdf"

    resp = client.post(
        f"/api/firms/{firm_id}/clients/{cedar_id}/documents",
        headers=headers,
        files=[
            ("files", (mixed_pdf.name, mixed_pdf.read_bytes(), "application/pdf")),
            ("files", (rotated_jpg.name, rotated_jpg.read_bytes(), "image/jpeg")),
            ("files", (corrupted_pdf.name, corrupted_pdf.read_bytes(), "application/pdf")),
        ],
    )
    assert resp.status_code == 202
    items = resp.json()["uploaded"]
    mixed_id, rot_id, bad_id = items[0]["document_id"], items[1]["document_id"], items[2]["document_id"]

    for _ in range(3):
        assert claim_and_process_next(session_factory) is True

    mixed_ext = client.get(
        f"/api/firms/{firm_id}/clients/{cedar_id}/documents/{mixed_id}/extraction",
        headers=headers,
    ).json()
    assert mixed_ext["status"] == "Ready"
    assert mixed_ext["page_count"] == 2
    assert mixed_ext["pages"][0]["extraction_method"] == "digital_text"
    assert mixed_ext["pages"][1]["extraction_method"] in ("local_ocr", "vision_ocr")

    rot_ext = client.get(
        f"/api/firms/{firm_id}/clients/{cedar_id}/documents/{rot_id}/extraction",
        headers=headers,
    ).json()
    assert rot_ext["status"] == "Ready"
    rot_upper = rot_ext["pages"][0]["transcription"].upper()
    assert "INVOICE" in rot_upper and "CT-205" in rot_upper

    bad_doc = client.get(
        f"/api/firms/{firm_id}/clients/{cedar_id}/documents/{bad_id}",
        headers=headers,
    ).json()
    assert bad_doc["status"] == "Failed"
    assert bad_doc["failure_stage"] == "extraction"
