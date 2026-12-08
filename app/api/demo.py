from fastapi import APIRouter, status

from app.api.deps import AdminContextDep
from app.db import SessionDep
from app.services import demo_service

router = APIRouter(prefix="/api/v1/demo", tags=["demo"])


@router.post("/seed", status_code=status.HTTP_201_CREATED)
async def seed_demo_data(ctx: AdminContextDep, session: SessionDep) -> dict[str, int]:
    """Fill the current organization with sample customers, invoices, tickets and policies."""
    return await demo_service.seed(session, ctx.organization_id, ctx.user.id)
