from typing import Literal

from pydantic import Field

from app.agents.tools.base import StrictInput, ToolContext, ToolError, ToolOutput, pydantic_tool, to_json
from app.models import ActorType, TaskStatus
from app.schemas.task import TaskCreate, TaskRead
from app.services import task_service


class ListTasksInput(StrictInput):
    status: Literal["pending", "in_progress", "completed", "any"] = Field(
        description='Only return tasks with this status, or "any" for all tasks.'
    )


async def _list_tasks(ctx: ToolContext, data: ListTasksInput) -> ToolOutput:
    status = None if data.status == "any" else TaskStatus(data.status)
    tasks = await task_service.list_tasks(ctx.session, ctx.organization_id, status)
    return to_json([TaskRead.model_validate(task) for task in tasks])


class CreateTaskInput(StrictInput):
    title: str = Field(description="Short task title, at most 200 characters.")
    description: str = Field(description="Details of the task. Use an empty string if none.")


async def _create_task(ctx: ToolContext, data: CreateTaskInput) -> ToolOutput:
    try:
        payload = TaskCreate(title=data.title, description=data.description or None)
    except ValueError as exc:
        raise ToolError(f"Invalid task: {exc}") from exc
    task = await task_service.create_task(
        ctx.session,
        ctx.organization_id,
        ctx.user_id,  # created on behalf of the person who started the run
        payload,
        actor_type=ActorType.AGENT,
        actor_id=ctx.invocation_id,
        audit_details={
            "agent": ctx.agent_name,
            "run_id": str(ctx.run_id),
            "approved_by": str(ctx.approved_by_id) if ctx.approved_by_id else None,
        },
    )
    return to_json(TaskRead.model_validate(task))


LIST_TASKS = pydantic_tool(
    name="list_tasks",
    description="List the organization's internal tasks, optionally filtered by status.",
    input_model=ListTasksInput,
    handler=_list_tasks,
)

CREATE_TASK = pydantic_tool(
    name="create_task",
    description=(
        "Create a new internal task (a to-do for the team). "
        "A human must approve this before it runs; if they reject it you will be told why."
    ),
    input_model=CreateTaskInput,
    handler=_create_task,
    requires_approval=True,
)
