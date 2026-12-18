from fastapi import APIRouter, Depends

from app.dependencies import TenantContext, require_client_access
from app.schemas import ClientWorkspaceOut

router = APIRouter(prefix="/api/firms/{firm_id}/clients/{client_id}", tags=["clients"])


@router.get("", response_model=ClientWorkspaceOut)
def get_client_workspace(ctx: TenantContext = Depends(require_client_access)):
    return ctx.client
