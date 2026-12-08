from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import OrgContextDep
from app.db import SessionDep
from app.models import TaskStatus
from app.schemas.task import TaskCreate, TaskRead
from app.services import task_service

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


@router.get("")
async def list_tasks(
    ctx: OrgContextDep,
    session: SessionDep,
    status_filter: Annotated[TaskStatus | None, Query(alias="status")] = None,
) -> list[TaskRead]:
    tasks = await task_service.list_tasks(session, ctx.organization_id, status_filter)
    return [TaskRead.model_validate(task) for task in tasks]


@router.get("/{task_id}")
async def get_task(task_id: UUID, ctx: OrgContextDep, session: SessionDep) -> TaskRead:
    task = await task_service.get_task(session, ctx.organization_id, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Task {task_id} not found",
        )
    return TaskRead.model_validate(task)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_task(data: TaskCreate, ctx: OrgContextDep, session: SessionDep) -> TaskRead:
    task = await task_service.create_task(session, ctx.organization_id, ctx.user.id, data)
    return TaskRead.model_validate(task)
