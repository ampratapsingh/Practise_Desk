from dataclasses import dataclass
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from sqlalchemy.orm import Session

from app.auth import decode_access_token
from app.database import get_db
from app.models import ClientAssignment, ClientWorkspace, Firm, FirmMembership, User


bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class TenantContext:
    user: User
    firm: Firm
    membership: FirmMembership
    client: ClientWorkspace | None = None


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication token")
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token payload")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")

    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


def require_firm_member(
    firm_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TenantContext:
    firm = db.get(Firm, firm_id)
    if not firm:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Firm not found")

    membership = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == firm_id, FirmMembership.user_id == user.id)
        .first()
    )
    if not membership:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied for this firm")

    return TenantContext(user=user, firm=firm, membership=membership)


def require_firm_admin(
    ctx: TenantContext = Depends(require_firm_member),
) -> TenantContext:
    if ctx.membership.role not in ("owner", "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Firm owner or admin role required")
    return ctx


def require_client_access(
    firm_id: str,
    client_id: str,
    ctx: TenantContext = Depends(require_firm_member),
    db: Session = Depends(get_db),
) -> TenantContext:
    client = (
        db.query(ClientWorkspace)
        .filter(ClientWorkspace.id == client_id, ClientWorkspace.firm_id == firm_id)
        .first()
    )
    if not client:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Client workspace not found in this firm",
        )

    if ctx.membership.role not in ("owner", "admin"):
        assigned = (
            db.query(ClientAssignment)
            .filter(
                ClientAssignment.firm_id == firm_id,
                ClientAssignment.client_workspace_id == client_id,
                ClientAssignment.user_id == ctx.user.id,
            )
            .first()
        )
        if not assigned:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not assigned to this client workspace",
            )

    ctx.client = client
    return ctx
