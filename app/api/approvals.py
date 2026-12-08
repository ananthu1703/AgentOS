from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from app.api.deps import OrgContext, OrgContextDep, require_role
from app.api.runs import schedule_run
from app.db import SessionDep
from app.models import OrgRole, ToolCallStatus
from app.schemas.run import ApprovalDecision, ToolCallRead
from app.services import run_service

router = APIRouter(prefix="/api/v1/approvals", tags=["approvals"])

ApproverContextDep = Annotated[OrgContext, Depends(require_role(OrgRole.APPROVER))]


@router.get("")
async def list_approvals(
    ctx: OrgContextDep,
    session: SessionDep,
    status_filter: Annotated[
        ToolCallStatus | None, Query(alias="status")
    ] = ToolCallStatus.PENDING_APPROVAL,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ToolCallRead]:
    """Agent actions that need (or needed) a human decision. Pending ones by default."""
    calls = await run_service.list_tool_calls(
        session, ctx.organization_id, status=status_filter, limit=limit, offset=offset
    )
    return [ToolCallRead.model_validate(call) for call in calls]


@router.post("/{tool_call_id}/approve")
async def approve(
    tool_call_id: UUID,
    data: ApprovalDecision,
    ctx: ApproverContextDep,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ToolCallRead:
    call = await run_service.decide_tool_call(
        session, ctx.organization_id, tool_call_id, ctx.user.id, approve=True, comment=data.comment
    )
    schedule_run(request, background_tasks, call.run_id)
    return ToolCallRead.model_validate(call)


@router.post("/{tool_call_id}/reject")
async def reject(
    tool_call_id: UUID,
    data: ApprovalDecision,
    ctx: ApproverContextDep,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> ToolCallRead:
    call = await run_service.decide_tool_call(
        session, ctx.organization_id, tool_call_id, ctx.user.id, approve=False, comment=data.comment
    )
    schedule_run(request, background_tasks, call.run_id)
    return ToolCallRead.model_validate(call)
