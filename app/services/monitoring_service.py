"""Aggregates for the monitoring page: runs, model usage and cost, tools, approvals.

Everything is computed on request from the rows the runtime already writes
(agent_runs, llm_calls, tool_calls), so there is nothing extra to keep in sync.
Evaluation runs are left out: they would skew real usage (and every one of
their approvals is an automatic rejection). Their cost shows on the
evaluations page instead.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Date, cast, extract
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import AgentRun, LLMCall, RunStatus, ToolCall, ToolCallStatus
from app.schemas.evaluation import EvaluationRead
from app.schemas.monitoring import (
    AgentStats,
    ApprovalStats,
    DailyStats,
    MonitoringSummary,
    RunStats,
    ToolStats,
    UsageStats,
)
from app.services import evaluation_service

# A human decided these (the call was approved, then ran).
_DECIDED_APPROVED = (ToolCallStatus.APPROVED, ToolCallStatus.EXECUTING, ToolCallStatus.SUCCEEDED, ToolCallStatus.FAILED)


async def get_summary(session: AsyncSession, organization_id: UUID, days: int) -> MonitoringSummary:
    since = datetime.now(UTC) - timedelta(days=days)
    runs = (
        select(AgentRun.id)
        .where(
            AgentRun.organization_id == organization_id,
            col(AgentRun.evaluation_id).is_(None),
            AgentRun.created_at >= since,
        )
        .scalar_subquery()
    )
    evaluations = await evaluation_service.list_evaluations(session, organization_id, limit=1)
    return MonitoringSummary(
        days=days,
        since=since,
        runs=await _run_stats(session, runs),
        usage=await _usage_stats(session, runs),
        agents=await _agent_stats(session, runs),
        tools=await _tool_stats(session, runs),
        approvals=await _approval_stats(session, runs),
        daily=await _daily_stats(session, runs, since.date()),
        latest_evaluation=EvaluationRead.model_validate(evaluations[0]) if evaluations else None,
    )


def _count_where(condition: Any) -> Any:
    return func.count().filter(condition)


async def _run_stats(session: AsyncSession, runs: Any) -> RunStats:
    status = col(AgentRun.status)
    total, completed, failed, awaiting, in_progress, avg_duration = (
        await session.exec(
            select(
                func.count(),
                _count_where(status == RunStatus.COMPLETED),
                _count_where(status == RunStatus.FAILED),
                _count_where(status == RunStatus.AWAITING_APPROVAL),
                _count_where(status.in_([RunStatus.QUEUED, RunStatus.RUNNING])),
                func.avg(extract("epoch", col(AgentRun.completed_at) - col(AgentRun.created_at))).filter(
                    status == RunStatus.COMPLETED
                ),
            ).where(col(AgentRun.id).in_(runs))
        )
    ).one()
    finished = completed + failed
    return RunStats(
        total=total,
        completed=completed,
        failed=failed,
        awaiting_approval=awaiting,
        in_progress=in_progress,
        success_rate=completed / finished if finished else None,
        avg_duration_seconds=_float(avg_duration),
    )


def _usage_columns() -> tuple[Any, ...]:
    return (
        func.count(LLMCall.id),
        func.coalesce(func.sum(LLMCall.input_tokens), 0),
        func.coalesce(func.sum(LLMCall.output_tokens), 0),
        func.coalesce(func.sum(LLMCall.cost_usd), 0),
        func.avg(LLMCall.latency_ms),
        func.percentile_cont(0.95).within_group(col(LLMCall.latency_ms)),
    )


async def _usage_stats(session: AsyncSession, runs: Any) -> UsageStats:
    calls, input_tokens, output_tokens, cost, avg_latency, p95, cache_read = (
        await session.exec(
            select(*_usage_columns(), func.coalesce(func.sum(LLMCall.cache_read_input_tokens), 0)).where(
                col(LLMCall.run_id).in_(runs)
            )
        )
    ).one()
    return UsageStats(
        llm_calls=calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_input_tokens=cache_read,
        cost_usd=Decimal(cost),
        avg_latency_ms=_float(avg_latency),
        p95_latency_ms=_float(p95),
    )


async def _agent_stats(session: AsyncSession, runs: Any) -> list[AgentStats]:
    llm_rows = (
        await session.exec(
            select(LLMCall.agent_name, *_usage_columns())
            .where(col(LLMCall.run_id).in_(runs))
            .group_by(LLMCall.agent_name)
        )
    ).all()
    tool_rows = {
        name: (calls, failed)
        for name, calls, failed in (
            await session.exec(
                select(
                    ToolCall.agent_name,
                    func.count(),
                    _count_where(col(ToolCall.status) == ToolCallStatus.FAILED),
                )
                .where(col(ToolCall.run_id).in_(runs))
                .group_by(ToolCall.agent_name)
            )
        ).all()
    }
    stats = [
        AgentStats(
            agent_name=name,
            llm_calls=calls,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=Decimal(cost),
            avg_latency_ms=_float(avg_latency),
            p95_latency_ms=_float(p95),
            tool_calls=tool_rows.get(name, (0, 0))[0],
            failed_tool_calls=tool_rows.get(name, (0, 0))[1],
        )
        for name, calls, input_tokens, output_tokens, cost, avg_latency, p95 in llm_rows
    ]
    return sorted(stats, key=lambda s: (-s.cost_usd, -s.llm_calls, s.agent_name))


async def _tool_stats(session: AsyncSession, runs: Any) -> list[ToolStats]:
    status = col(ToolCall.status)
    decided = col(ToolCall.decided_by_id).is_not(None)
    rows = (
        await session.exec(
            select(
                ToolCall.tool_name,
                func.count(),
                _count_where(status == ToolCallStatus.FAILED),
                _count_where(decided & status.in_(_DECIDED_APPROVED)),
                _count_where(status == ToolCallStatus.REJECTED),
            )
            .where(col(ToolCall.run_id).in_(runs))
            .group_by(ToolCall.tool_name)
            .order_by(func.count().desc(), ToolCall.tool_name)
        )
    ).all()
    return [
        ToolStats(tool_name=name, calls=calls, failed=failed, approved=approved, rejected=rejected)
        for name, calls, failed, approved, rejected in rows
    ]


async def _approval_stats(session: AsyncSession, runs: Any) -> ApprovalStats:
    status = col(ToolCall.status)
    decided = col(ToolCall.decided_by_id).is_not(None)
    requested, approved, rejected, pending, median = (
        await session.exec(
            select(
                func.count(),
                _count_where(decided & status.in_(_DECIDED_APPROVED)),
                _count_where(status == ToolCallStatus.REJECTED),
                _count_where(status == ToolCallStatus.PENDING_APPROVAL),
                func.percentile_cont(0.5).within_group(
                    extract("epoch", col(ToolCall.decided_at) - col(ToolCall.created_at))
                ),
            ).where(col(ToolCall.run_id).in_(runs), col(ToolCall.requires_approval))
        )
    ).one()
    return ApprovalStats(
        requested=requested,
        approved=approved,
        rejected=rejected,
        pending=pending,
        median_decision_seconds=_float(median),
    )


async def _daily_stats(session: AsyncSession, runs: Any, first_day: date) -> list[DailyStats]:
    run_day = cast(func.timezone("UTC", AgentRun.created_at), Date)
    call_day = cast(func.timezone("UTC", LLMCall.created_at), Date)
    run_rows = (
        await session.exec(
            select(
                run_day,
                func.count(),
                _count_where(col(AgentRun.status) == RunStatus.FAILED),
            )
            .where(col(AgentRun.id).in_(runs))
            .group_by(run_day)
        )
    ).all()
    usage_rows = (
        await session.exec(
            select(
                call_day,
                func.coalesce(func.sum(LLMCall.input_tokens + LLMCall.output_tokens), 0),
                func.coalesce(func.sum(LLMCall.cost_usd), 0),
            )
            .where(col(LLMCall.run_id).in_(runs))
            .group_by(call_day)
        )
    ).all()
    by_day_runs = {day: (count, failed) for day, count, failed in run_rows}
    by_day_usage = {day: (tokens, cost) for day, tokens, cost in usage_rows}
    today = datetime.now(UTC).date()
    days = [first_day + timedelta(days=n) for n in range((today - first_day).days + 1)]
    return [
        DailyStats(
            day=day,
            runs=by_day_runs.get(day, (0, 0))[0],
            failed=by_day_runs.get(day, (0, 0))[1],
            tokens=by_day_usage.get(day, (0, 0))[0],
            cost_usd=Decimal(by_day_usage.get(day, (0, 0))[1]),
        )
        for day in days
    ]


def _float(value: Any) -> float | None:
    return None if value is None else round(float(value), 1)
