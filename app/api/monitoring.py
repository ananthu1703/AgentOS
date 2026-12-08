from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import OrgContextDep
from app.db import SessionDep
from app.schemas.monitoring import MonitoringSummary
from app.services import monitoring_service

router = APIRouter(prefix="/api/v1/monitoring", tags=["monitoring"])


@router.get("")
async def get_monitoring(
    ctx: OrgContextDep,
    session: SessionDep,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> MonitoringSummary:
    """Runs, model usage and cost, tool and approval activity over the last `days` days."""
    return await monitoring_service.get_summary(session, ctx.organization_id, days)
