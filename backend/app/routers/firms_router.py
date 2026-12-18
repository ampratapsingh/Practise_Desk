from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import get_db
from app.dependencies import TenantContext, require_firm_admin, require_firm_member
from app.models import ClientAssignment, ClientWorkspace, FirmMembership, User
from app.schemas import (
    AssignClientRequest,
    ClientWorkspaceOut,
    CreateClientRequest,
    InviteMemberRequest,
    MemberOut,
)

router = APIRouter(prefix="/api/firms/{firm_id}", tags=["firms"])


@router.get("/members", response_model=list[MemberOut])
def list_members(ctx: TenantContext = Depends(require_firm_admin), db: Session = Depends(get_db)):
    rows = (
        db.query(FirmMembership, User)
        .join(User, FirmMembership.user_id == User.id)
        .filter(FirmMembership.firm_id == ctx.firm.id)
        .all()
    )
    assignments = (
        db.query(ClientAssignment)
        .filter(ClientAssignment.firm_id == ctx.firm.id)
        .all()
    )
    by_user: dict[str, list[str]] = {}
    for a in assignments:
        by_user.setdefault(a.user_id, []).append(a.client_workspace_id)

    return [
        MemberOut(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=membership.role,  # type: ignore[arg-type]
            assigned_client_ids=by_user.get(user.id, []),
        )
        for membership, user in rows
    ]


@router.post("/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def invite_or_create_member(
    payload: InviteMemberRequest,
    ctx: TenantContext = Depends(require_firm_admin),
    db: Session = Depends(get_db),
):
    email = payload.email.lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            email=email,
            full_name=payload.full_name.strip(),
            password_hash=hash_password(payload.password),
        )
        db.add(user)
        db.flush()

    existing_membership = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == ctx.firm.id, FirmMembership.user_id == user.id)
        .first()
    )
    if existing_membership:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User is already a member of this firm")

    membership = FirmMembership(firm_id=ctx.firm.id, user_id=user.id, role=payload.role)
    db.add(membership)
    db.commit()

    return MemberOut(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=membership.role,  # type: ignore[arg-type]
        assigned_client_ids=[],
    )


@router.get("/clients", response_model=list[ClientWorkspaceOut])
def list_accessible_clients(ctx: TenantContext = Depends(require_firm_member), db: Session = Depends(get_db)):
    query = db.query(ClientWorkspace).filter(ClientWorkspace.firm_id == ctx.firm.id)
    if ctx.membership.role not in ("owner", "admin"):
        assigned_ids = [
            row.client_workspace_id
            for row in db.query(ClientAssignment.client_workspace_id)
            .filter(
                ClientAssignment.firm_id == ctx.firm.id,
                ClientAssignment.user_id == ctx.user.id,
            )
            .all()
        ]
        if not assigned_ids:
            return []
        query = query.filter(ClientWorkspace.id.in_(assigned_ids))
    return query.order_by(ClientWorkspace.created_at.asc()).all()


@router.post("/clients", response_model=ClientWorkspaceOut, status_code=status.HTTP_201_CREATED)
def create_client_workspace(
    payload: CreateClientRequest,
    ctx: TenantContext = Depends(require_firm_admin),
    db: Session = Depends(get_db),
):
    existing = (
        db.query(ClientWorkspace)
        .filter(ClientWorkspace.firm_id == ctx.firm.id, ClientWorkspace.code == payload.code)
        .first()
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Client code already exists in this firm")

    client = ClientWorkspace(
        firm_id=ctx.firm.id,
        name=payload.name.strip(),
        code=payload.code,
    )
    db.add(client)
    db.commit()
    db.refresh(client)
    return client


@router.post("/clients/{client_id}/assign", status_code=status.HTTP_201_CREATED)
def assign_member_to_client(
    client_id: str,
    payload: AssignClientRequest,
    ctx: TenantContext = Depends(require_firm_admin),
    db: Session = Depends(get_db),
):
    client = (
        db.query(ClientWorkspace)
        .filter(ClientWorkspace.id == client_id, ClientWorkspace.firm_id == ctx.firm.id)
        .first()
    )
    if not client:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Client workspace not found in this firm")

    target_membership = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == ctx.firm.id, FirmMembership.user_id == payload.user_id)
        .first()
    )
    if not target_membership:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user is not a member of this firm",
        )

    existing = (
        db.query(ClientAssignment)
        .filter(
            ClientAssignment.client_workspace_id == client_id,
            ClientAssignment.user_id == payload.user_id,
        )
        .first()
    )
    if existing:
        return {"assigned": True, "already_assigned": True}

    db.add(
        ClientAssignment(
            firm_id=ctx.firm.id,
            client_workspace_id=client_id,
            user_id=payload.user_id,
        )
    )
    db.commit()
    return {"assigned": True, "already_assigned": False}
