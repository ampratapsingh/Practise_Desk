from pathlib import Path
import fitz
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


def _make_pdf(text_line: str) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text_line)
    data = doc.tobytes()
    doc.close()
    return data


def test_long_agreement_buried_clause_and_honest_no_answer(test_env):
    if not FIXTURES_DIR.exists():
        pytest.skip("Demo fixtures directory not present")

    client, session_factory = test_env
    firm_id, cedar_id, headers = _login_and_get_workspace(client, "CEDAR")

    agreement = FIXTURES_DIR / "03_Cedar_Fulfilment" / "02_vendor_agreement_24_pages.pdf"
    notice = FIXTURES_DIR / "03_Cedar_Fulfilment" / "01_cold_chain_service_notice.pdf"

    resp = client.post(
        f"/api/firms/{firm_id}/clients/{cedar_id}/documents",
        headers=headers,
        files=[
            ("files", (agreement.name, agreement.read_bytes(), "application/pdf")),
            ("files", (notice.name, notice.read_bytes(), "application/pdf")),
        ],
    )
    assert resp.status_code == 202
    assert claim_and_process_next(session_factory) is True
    assert claim_and_process_next(session_factory) is True

    # 1. Buried clause on Page 13 (temperature-controlled shipment 14 calendar days)
    ask_resp = client.post(
        f"/api/firms/{firm_id}/clients/{cedar_id}/chat/ask",
        headers=headers,
        json={
            "question": "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline?"
        },
    )
    assert ask_resp.status_code == 200
    data = ask_resp.json()
    assert data["cache_hit"] is False
    cited_pages = {(c["filename"], c["page_number"]) for c in data["citations"]}
    assert ("02_vendor_agreement_24_pages.pdf", 13) in cited_pages
    assert any("14 calendar days" in c["passage"] for c in data["citations"])

    # 2. Honest no-answer on unsupported question
    no_ans = client.post(
        f"/api/firms/{firm_id}/clients/{cedar_id}/chat/ask",
        headers=headers,
        json={"question": "What is the CEO's personal passport number?"},
    )
    assert no_ans.status_code == 200
    assert no_ans.json()["answer"].startswith("Not found in the indexed documents")
    assert no_ans.json()["citations"] == []


def test_query_cache_reuse_invalidation_and_session_isolation(test_env):
    client, session_factory = test_env
    firm_id, juniper_id, headers = _login_and_get_workspace(client, "JUNIPER")
    _, meridian_id, _ = _login_and_get_workspace(client, "MERIDIAN")

    pdf1 = _make_pdf("Supplier Alpha Steel Corp supplied 100 MT steel plates. GSTIN: 27ALPHA1234F1Z5.")
    pdf2 = _make_pdf("Supplier Beta Timber Ltd supplied kiln-dried pine. GSTIN: 29BETA5678G1Z2.")

    # Upload & process pdf1
    r1 = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/documents",
        headers=headers,
        files=[("files", ("steel.pdf", pdf1, "application/pdf"))],
    )
    assert r1.status_code == 202
    assert claim_and_process_next(session_factory) is True

    # Upload pdf2 but leave it Queued (NOT Ready yet)
    r2 = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/documents",
        headers=headers,
        files=[("files", ("timber.pdf", pdf2, "application/pdf"))],
    )
    assert r2.status_code == 202

    # Query while pdf2 is still Queued -> only pdf1 is searchable, cache miss
    q1 = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/chat/ask",
        headers=headers,
        json={"question": "Who supplied steel plates and what is their GSTIN?"},
    ).json()
    assert q1["cache_hit"] is False
    assert any("Alpha Steel" in c["passage"] for c in q1["citations"])

    # Repeat query -> cache hit!
    q2 = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/chat/ask",
        headers=headers,
        json={"question": "Who supplied steel plates and what is their GSTIN?"},
    ).json()
    assert q2["cache_hit"] is True
    assert q2["cache_key"] == q1["cache_key"]

    # Queued pdf2 is not yet searchable
    q_queued = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/chat/ask",
        headers=headers,
        json={"question": "Who supplied kiln-dried pine?"},
    ).json()
    assert q_queued["answer"].startswith("Not found in the indexed documents")

    # Process pdf2 -> Ready, bumps index_version -> invalidates cache!
    assert claim_and_process_next(session_factory) is True

    q3 = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/chat/ask",
        headers=headers,
        json={"question": "Who supplied steel plates and what is their GSTIN?"},
    ).json()
    assert q3["cache_hit"] is False
    assert q3["index_version"] > q1["index_version"]

    # Now pdf2 is searchable
    q_timber = client.post(
        f"/api/firms/{firm_id}/clients/{juniper_id}/chat/ask",
        headers=headers,
        json={"question": "Who supplied kiln-dried pine?"},
    ).json()
    assert any("Beta Timber" in c["passage"] for c in q_timber["citations"])

    # Switching to Meridian with Juniper's session_id is rejected
    cross_session = client.post(
        f"/api/firms/{firm_id}/clients/{meridian_id}/chat/ask",
        headers=headers,
        json={"question": "Who supplied steel?", "session_id": q1["session_id"]},
    )
    assert cross_session.status_code == 404
