from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import ActorType, Task, TaskStatus
from app.schemas.task import TaskCreate
from app.services import audit_service

# Every query filters by organization_id: a task from another organization
# behaves exactly like a task that doesn't exist.


async def list_tasks(
    session: AsyncSession, organization_id: UUID, status: TaskStatus | None = None
) -> Sequence[Task]:
    query = select(Task).where(Task.organization_id == organization_id)
    if status is not None:
        query = query.where(Task.status == status)
    query = query.order_by(col(Task.created_at), col(Task.id))
    return (await session.exec(query)).all()


async def get_task(session: AsyncSession, organization_id: UUID, task_id: UUID) -> Task | None:
    result = await session.exec(
        select(Task).where(Task.id == task_id, Task.organization_id == organization_id)
    )
    return result.first()


async def create_task(
    session: AsyncSession,
    organization_id: UUID,
    user_id: UUID,
    data: TaskCreate,
    *,
    actor_type: ActorType = ActorType.USER,
    actor_id: UUID | None = None,
    audit_details: dict[str, Any] | None = None,
) -> Task:
    """Create a task owned by `user_id`.

    By default the user is also the audited actor; an agent acting on the
    user's behalf passes its own actor_type/actor_id.
    """
    task = Task(organization_id=organization_id, created_by_id=user_id, **data.model_dump())
    session.add(task)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=actor_type,
        actor_id=actor_id if actor_id is not None else user_id,
        action="task.created",
        resource_type="task",
        resource_id=task.id,
        details={"title": task.title, "status": task.status, **(audit_details or {})},
    )
    await session.commit()
    return task
