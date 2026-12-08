from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status

from app.agents.runtime import execute_run
from app.api.deps import OrgContextDep
from app.db import SessionDep
from app.models import RunStatus
from app.schemas.run import RunCreate, RunDetail, RunRead
from app.services import run_service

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
