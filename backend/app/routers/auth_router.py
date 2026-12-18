import re
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import create_access_token, hash_password, verify_password
from app.database import get_db
from app.dependencies import get_current_user
from app.models import Firm, FirmMembership, User
from app.schemas import (
    AuthResponse,
    FirmMembershipOut,
    LoginRequest,
    MeResponse,
    SignupRequest,
    UserSummary,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _slugify(value: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "practice"
    return f"{base[:48]}-{uuid.uuid4().hex[:6]}"


def _build_firm_memberships(db: Session, user_id: str) -> list[FirmMembershipOut]:
    rows = (
        db.query(FirmMembership, Firm)
        .join(Firm, FirmMembership.firm_id == Firm.id)
        .filter(FirmMembership.user_id == user_id)
        .all()
    )
    return [
        FirmMembershipOut(
            firm_id=firm.id,
            firm_name=firm.name,
            firm_slug=firm.slug,
            is_solo=firm.is_solo,
            role=membership.role,  # type: ignore[arg-type]
        )
        for membership, firm in rows
    ]


@router.post("/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: Session = Depends(get_db)):
    existing = db.query(User).filter(User.email == payload.email.lower()).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(
        email=payload.email.lower(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.flush()

    practice_name = (
        payload.firm_name.strip()
        if payload.firm_name and payload.firm_name.strip()
        else f"{user.full_name}'s Practice"
    )
    # Signing up ALWAYS creates a new isolated firm for the user; never joins an existing firm.
    firm = Firm(
        name=practice_name,
        slug=_slugify(practice_name),
        is_solo=payload.is_solo,
    )
    db.add(firm)
    db.flush()

    membership = FirmMembership(firm_id=firm.id, user_id=user.id, role="owner")
    db.add(membership)
    db.commit()

    token = create_access_token(user.id, user.email)
    return AuthResponse(
        access_token=token,
        user=UserSummary(id=user.id, email=user.email, full_name=user.full_name),
        firms=_build_firm_memberships(db, user.id),
    )


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    token = create_access_token(user.id, user.email)
    return AuthResponse(
        access_token=token,
        user=UserSummary(id=user.id, email=user.email, full_name=user.full_name),
        firms=_build_firm_memberships(db, user.id),
    )


@router.get("/me", response_model=MeResponse)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return MeResponse(
        user=UserSummary(id=user.id, email=user.email, full_name=user.full_name),
        firms=_build_firm_memberships(db, user.id),
    )
