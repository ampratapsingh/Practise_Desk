from app.seed import DEMO_PASSWORD


def _login(client, email: str, password: str = DEMO_PASSWORD) -> dict:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_signup_creates_isolated_solo_firm(client):
    resp = client.post(
        "/api/auth/signup",
        json={
            "email": "solo@example.com",
            "full_name": "Solo Accountant",
            "password": "strong-password-123",
            "is_solo": True,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert len(data["firms"]) == 1
    assert data["firms"][0]["role"] == "owner"
    assert data["firms"][0]["is_solo"] is True
    assert data["firms"][0]["firm_slug"] not in ("northstar-advisory", "apex-tax-audit")

    # Solo user cannot access Northstar's firms or clients
    token = data["access_token"]
    ns_login = _login(client, "owner@northstar.demo")
    ns_firm_id = ns_login["firms"][0]["firm_id"]

    denied = client.get(
        f"/api/firms/{ns_firm_id}/clients",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert denied.status_code == 403


def test_cross_firm_and_unassigned_client_isolation(client):
    ns_owner = _login(client, "owner@northstar.demo")
    ns_firm_id = ns_owner["firms"][0]["firm_id"]

    alice = _login(client, "alice@northstar.demo")
    alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}

    # Alice should only see Juniper and Meridian, NOT Cedar
    alice_clients_resp = client.get(f"/api/firms/{ns_firm_id}/clients", headers=alice_headers)
    assert alice_clients_resp.status_code == 200
    alice_codes = {c["code"] for c in alice_clients_resp.json()}
    assert alice_codes == {"JUNIPER", "MERIDIAN"}

    # Owner sees all 3 Northstar clients
    owner_headers = {"Authorization": f"Bearer {ns_owner['access_token']}"}
    owner_clients = client.get(f"/api/firms/{ns_firm_id}/clients", headers=owner_headers).json()
    cedar_id = next(c["id"] for c in owner_clients if c["code"] == "CEDAR")
    juniper_id = next(c["id"] for c in owner_clients if c["code"] == "JUNIPER")

    # Alice is denied access to unassigned Cedar workspace within the same firm
    cedar_denied = client.get(
        f"/api/firms/{ns_firm_id}/clients/{cedar_id}",
        headers=alice_headers,
    )
    assert cedar_denied.status_code == 403

    # Alice can access assigned Juniper workspace
    juniper_ok = client.get(
        f"/api/firms/{ns_firm_id}/clients/{juniper_id}",
        headers=alice_headers,
    )
    assert juniper_ok.status_code == 200

    # Apex owner (Firm 2) is denied access to Northstar's Juniper workspace
    apex_owner = _login(client, "owner@apex.demo")
    apex_headers = {"Authorization": f"Bearer {apex_owner['access_token']}"}
    cross_firm_denied = client.get(
        f"/api/firms/{ns_firm_id}/clients/{juniper_id}",
        headers=apex_headers,
    )
    assert cross_firm_denied.status_code == 403


def test_client_user_cannot_perform_admin_actions(client):
    juniper_user = _login(client, "juniper.client@northstar.demo")
    firm_id = juniper_user["firms"][0]["firm_id"]
    headers = {"Authorization": f"Bearer {juniper_user['access_token']}"}

    # Client user only sees Juniper
    clients_resp = client.get(f"/api/firms/{firm_id}/clients", headers=headers)
    assert clients_resp.status_code == 200
    assert [c["code"] for c in clients_resp.json()] == ["JUNIPER"]

    # Client user cannot create a new client workspace or list firm members
    create_resp = client.post(
        f"/api/firms/{firm_id}/clients",
        headers=headers,
        json={"name": "Unauthorized Client", "code": "UNAUTH"},
    )
    assert create_resp.status_code == 403

    members_resp = client.get(f"/api/firms/{firm_id}/members", headers=headers)
    assert members_resp.status_code == 403
