from sqlalchemy.orm import Session

from app.auth import hash_password
from app.models import ClientAssignment, ClientWorkspace, Firm, FirmMembership, User

DEMO_PASSWORD = "demo-password-123"


def seed_demo_data(db: Session) -> dict:
    """Idempotently seed two independent firms and client workspaces for demo/testing."""
    if db.query(Firm).filter(Firm.slug == "northstar-advisory").first():
        return {"seeded": False}

    pw_hash = hash_password(DEMO_PASSWORD)

    # Users
    ns_owner = User(email="owner@northstar.demo", full_name="Priya Nair", password_hash=pw_hash)
    ns_alice = User(email="alice@northstar.demo", full_name="Alice Menon", password_hash=pw_hash)
    ns_bob = User(email="bob@northstar.demo", full_name="Bob Kapoor", password_hash=pw_hash)
    ns_juniper_client = User(email="juniper.client@northstar.demo", full_name="Juniper Ops", password_hash=pw_hash)
    apex_owner = User(email="owner@apex.demo", full_name="Rohan Verma", password_hash=pw_hash)

    db.add_all([ns_owner, ns_alice, ns_bob, ns_juniper_client, apex_owner])
    db.flush()

    # Firms
    firm_ns = Firm(name="Northstar Advisory LLP", slug="northstar-advisory", is_solo=False)
    firm_apex = Firm(name="Apex Tax & Audit", slug="apex-tax-audit", is_solo=False)
    db.add_all([firm_ns, firm_apex])
    db.flush()

    # Memberships
    db.add_all(
        [
            FirmMembership(firm_id=firm_ns.id, user_id=ns_owner.id, role="owner"),
            FirmMembership(firm_id=firm_ns.id, user_id=ns_alice.id, role="accountant"),
            FirmMembership(firm_id=firm_ns.id, user_id=ns_bob.id, role="accountant"),
            FirmMembership(firm_id=firm_ns.id, user_id=ns_juniper_client.id, role="client_user"),
            FirmMembership(firm_id=firm_apex.id, user_id=apex_owner.id, role="owner"),
        ]
    )

    # Client Workspaces
    c_juniper = ClientWorkspace(firm_id=firm_ns.id, name="Juniper Transit", code="JUNIPER")
    c_meridian = ClientWorkspace(firm_id=firm_ns.id, name="Meridian Venue Works", code="MERIDIAN")
    c_cedar = ClientWorkspace(firm_id=firm_ns.id, name="Cedar Fulfilment", code="CEDAR")
    c_apex = ClientWorkspace(firm_id=firm_apex.id, name="Apex Logistics", code="APEX-LOG")
    db.add_all([c_juniper, c_meridian, c_cedar, c_apex])
    db.flush()

    # Client Assignments
    db.add_all(
        [
            ClientAssignment(firm_id=firm_ns.id, client_workspace_id=c_juniper.id, user_id=ns_alice.id),
            ClientAssignment(firm_id=firm_ns.id, client_workspace_id=c_meridian.id, user_id=ns_alice.id),
            ClientAssignment(firm_id=firm_ns.id, client_workspace_id=c_cedar.id, user_id=ns_bob.id),
            ClientAssignment(firm_id=firm_ns.id, client_workspace_id=c_juniper.id, user_id=ns_juniper_client.id),
        ]
    )

    db.commit()
    return {"seeded": True}
