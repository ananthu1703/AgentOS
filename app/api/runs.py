from collections.abc import AsyncIterable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from fastapi.sse import EventSourceResponse, ServerSentEvent

from app.agents.runtime import execute_run
from app.api.deps import OrgContextDep
from app.db import SessionDep
from app.models import RunStatus
from app.schemas.run import RunCreate, RunDetail, RunRead, TraceSpanRead
from app.services import run_events, run_service

router = APIRouter(prefix="/api/v1/runs", tags=["agent runs"])


def schedule_run(request: Request, background_tasks: BackgroundTasks, run_id: UUID) -> None:
    """Execute (or resume) a run after the HTTP response has been sent."""
    background_tasks.add_task(
        execute_run, run_id, request.app.state.session_factory, request.app.state.llm
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def create_run(
    data: RunCreate,
    ctx: OrgContextDep,
    session: SessionDep,
    request: Request,
    background_tasks: BackgroundTasks,
) -> RunRead:
    """Ask the agents to do something. Returns immediately; poll GET /runs/{id}."""
    run = await run_service.create_run(session, ctx.organization_id, ctx.user.id, data)
    schedule_run(request, background_tasks, run.id)
    return RunRead.model_validate(run)


@router.get("")
async def list_runs(
    ctx: OrgContextDep,
    session: SessionDep,
    status_filter: Annotated[RunStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RunRead]:
    runs = await run_service.list_runs(
        session, ctx.organization_id, status=status_filter, limit=limit, offset=offset
    )
    return [RunRead.model_validate(run) for run in runs]


@router.get("/{run_id}")
async def get_run(run_id: UUID, ctx: OrgContextDep, session: SessionDep) -> RunDetail:
    detail = await run_service.get_run_detail(session, ctx.organization_id, run_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return detail


_FINISHED = {RunStatus.COMPLETED, RunStatus.FAILED}


@router.get("/{run_id}/trace")
async def get_run_trace(run_id: UUID, ctx: OrgContextDep, session: SessionDep) -> list[TraceSpanRead]:
    """The run's OpenTelemetry spans (agents, model calls, tools), for the trace view."""
    spans = await run_service.get_trace(session, ctx.organization_id, run_id)
    if spans is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return [TraceSpanRead.model_validate(span) for span in spans]


async def visible_run(run_id: UUID, ctx: OrgContextDep, session: SessionDep, response: Response) -> UUID:
    """The run, if it belongs to the caller's organization.

    A dependency because it runs before the stream starts: a 404 can still be sent,
    and headers can still be set (the endpoint body runs after they're sent).
    """
    if await run_service.get_run(session, ctx.organization_id, run_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    # Proxies that compress (the Next.js server does) would buffer the whole stream;
    # "no-transform" tells them to pass it through untouched.
    response.headers["Cache-Control"] = "no-cache, no-transform"
    return run_id


@router.get("/{run_id}/events", response_class=EventSourceResponse)
async def stream_run_events(
    run_id: Annotated[UUID, Depends(visible_run)], ctx: OrgContextDep, session: SessionDep, request: Request
) -> AsyncIterable[ServerSentEvent]:
    """Live events of a run (Server-Sent Events), until it completes or fails.

    `status` first (the current status), then as they happen: `thinking`, `text`
    (what an agent is writing), `step` (reload the run) and `status`.
    """
    await session.close()  # don't hold a pooled connection for the life of the stream

    async with run_events.listen(run_id) as events:
        # Read the status only once listening, so nothing in between is missed.
        async with request.app.state.session_factory() as fresh:
            current = await run_service.get_run(fresh, ctx.organization_id, run_id)
        assert current is not None
        yield ServerSentEvent(event="status", data={"status": current.status})
        if current.status in _FINISHED:
            return
        async for event in events:
            yield ServerSentEvent(event=event["event"], data=event["data"])
            if event["event"] == "status" and event["data"].get("status") in _FINISHED:
                return
