from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import ActorType, AgentInvocation, AgentRun, LLMCall, RunStatus, ToolCall, TraceSpan
from app.models import ToolCallStatus
from app.schemas.run import (
    InvocationRead,
    RunCreate,
    RunDetail,
    RunRead,
    RunUsage,
    ToolCallRead,
)
from app.services import audit_service
from app.services.errors import ConflictError, NotFoundError


async def create_run(
    session: AsyncSession, organization_id: UUID, user_id: UUID, data: RunCreate
) -> AgentRun:
    run = AgentRun(organization_id=organization_id, created_by_id=user_id, request=data.request)
    session.add(run)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=user_id,
        action="run.created",
        resource_type="agent_run",
        resource_id=run.id,
        details={"request": data.request[:500]},
    )
    await session.commit()
    return run


async def list_runs(
    session: AsyncSession,
    organization_id: UUID,
    *,
    status: RunStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> Sequence[AgentRun]:
    query = select(AgentRun).where(
        AgentRun.organization_id == organization_id,
        col(AgentRun.evaluation_id).is_(None),  # evaluation runs are listed with their evaluation
    )
    if status is not None:
        query = query.where(AgentRun.status == status)
    query = query.order_by(col(AgentRun.created_at).desc()).limit(limit).offset(offset)
    return (await session.exec(query)).all()


async def get_run(session: AsyncSession, organization_id: UUID, run_id: UUID) -> AgentRun | None:
    return (
        await session.exec(
            select(AgentRun).where(AgentRun.id == run_id, AgentRun.organization_id == organization_id)
        )
    ).first()


async def get_trace(session: AsyncSession, organization_id: UUID, run_id: UUID) -> Sequence[TraceSpan] | None:
    """The run's spans in start order (None if the run isn't in this organization)."""
    if await get_run(session, organization_id, run_id) is None:
        return None
    return (
        await session.exec(
            select(TraceSpan).where(TraceSpan.run_id == run_id).order_by(col(TraceSpan.start_time))
        )
    ).all()


async def get_run_detail(
    session: AsyncSession, organization_id: UUID, run_id: UUID
) -> RunDetail | None:
    run = (
        await session.exec(
            select(AgentRun).where(
                AgentRun.id == run_id, AgentRun.organization_id == organization_id
            )
        )
    ).first()
    if run is None:
        return None

    invocations = (
        await session.exec(
            select(AgentInvocation)
            .where(AgentInvocation.run_id == run.id)
            .order_by(col(AgentInvocation.created_at))
        )
    ).all()
    tool_calls = (
        await session.exec(
            select(ToolCall).where(ToolCall.run_id == run.id).order_by(col(ToolCall.created_at))
        )
    ).all()
    calls, input_tokens, output_tokens, cache_read, cache_write, cost = (
        await session.exec(
            select(
                func.count(),
                func.coalesce(func.sum(LLMCall.input_tokens), 0),
                func.coalesce(func.sum(LLMCall.output_tokens), 0),
                func.coalesce(func.sum(LLMCall.cache_read_input_tokens), 0),
                func.coalesce(func.sum(LLMCall.cache_creation_input_tokens), 0),
                func.coalesce(func.sum(LLMCall.cost_usd), 0),
            ).where(LLMCall.run_id == run.id)
        )
    ).one()

    return RunDetail(
        **RunRead.model_validate(run).model_dump(),
        usage=RunUsage(
            llm_calls=calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_input_tokens=cache_read,
            cache_creation_input_tokens=cache_write,
            cost_usd=Decimal(cost),
        ),
        invocations=[InvocationRead.model_validate(i) for i in invocations],
        tool_calls=[ToolCallRead.model_validate(c) for c in tool_calls],
    )


# --- Approvals -----------------------------------------------------------------


async def list_tool_calls(
    session: AsyncSession,
    organization_id: UUID,
    *,
    status: ToolCallStatus | None = ToolCallStatus.PENDING_APPROVAL,
    limit: int = 50,
    offset: int = 0,
) -> Sequence[ToolCall]:
    query = select(ToolCall).where(
        ToolCall.organization_id == organization_id, col(ToolCall.requires_approval)
    )
    if status is not None:
        query = query.where(ToolCall.status == status)
    query = query.order_by(col(ToolCall.created_at).desc()).limit(limit).offset(offset)
    return (await session.exec(query)).all()


async def decide_tool_call(
    session: AsyncSession,
    organization_id: UUID,
    tool_call_id: UUID,
    decided_by_id: UUID,
    *,
    approve: bool,
    comment: str | None,
) -> ToolCall:
    """Record a human decision and queue the paused run to resume.

    The caller must then start the run worker (see app.api.approvals).
    """
    call = (
        await session.exec(
            select(ToolCall)
            .where(ToolCall.id == tool_call_id, ToolCall.organization_id == organization_id)
            .with_for_update()  # two reviewers clicking at once: one wins, one gets 409
        )
    ).first()
    if call is None:
        raise NotFoundError("Approval request not found")
    if call.status != ToolCallStatus.PENDING_APPROVAL:
        raise ConflictError(f"This action was already decided (status: {call.status})")

    call.status = ToolCallStatus.APPROVED if approve else ToolCallStatus.REJECTED
    call.decided_by_id = decided_by_id
    call.decided_at = datetime.now(UTC)
    call.decision_comment = comment
    session.add(call)

    run = await session.get(AgentRun, call.run_id, with_for_update={"key_share": True})  # see runtime.RUN_LOCK
    assert run is not None
    if run.status == RunStatus.AWAITING_APPROVAL:
        run.status = RunStatus.QUEUED
        session.add(run)

    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=decided_by_id,
        action="tool.approved" if approve else "tool.rejected",
        resource_type="tool_call",
        resource_id=call.id,
        details={
            "agent": call.agent_name,
            "tool": call.tool_name,
            "run_id": str(call.run_id),
            "comment": comment,
        },
    )
    await session.commit()
    return call
