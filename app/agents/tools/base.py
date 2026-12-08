"""The tool framework shared by every agent tool (built-in and MCP)."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlmodel.ext.asyncio.session import AsyncSession

# A tool returns either text or a list of Claude content blocks (e.g. search results).
ToolOutput = str | list[dict[str, Any]]


@dataclass(frozen=True)
class ToolContext:
    """What a tool may act on: one organization, on behalf of the run's creator."""

    session: AsyncSession
    engine: AsyncEngine
    organization_id: Any  # UUID
    user_id: Any  # UUID
    run_id: Any  # UUID
    agent_name: str
    invocation_id: Any  # UUID
    approved_by_id: Any | None  # UUID of the human who approved this call, if any


class ToolError(Exception):
    """An expected failure, reported back to the agent instead of failing the run."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[ToolContext, dict[str, Any]], Awaitable[ToolOutput]]
    requires_approval: bool = False
    # Strict mode guarantees Claude's input matches the schema. Only for schemas we
    # control: external (MCP) schemas may use features strict mode doesn't support.
    strict: bool = True
    # Runs before a human is asked to approve. Raises ToolError (or ValidationError)
    # for input that could never be right, so the agent fixes it instead of a
    # reviewer having to reject it.
    check: Callable[[ToolContext, dict[str, Any]], Awaitable[None]] | None = None

    def to_api(self) -> dict[str, Any]:
        """Tool definition in the Claude API format."""
        definition: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }
        if self.strict:
            definition["strict"] = True
        return definition


class StrictInput(BaseModel):
    # additionalProperties: false in the schema, as strict tool use requires.
    model_config = ConfigDict(extra="forbid")


def pydantic_tool[M: BaseModel](
    *,
    name: str,
    description: str,
    input_model: type[M],
    handler: Callable[[ToolContext, M], Awaitable[ToolOutput]],
    requires_approval: bool = False,
    precheck: Callable[[ToolContext, M], Awaitable[None]] | None = None,
) -> Tool:
    """Build a tool whose input schema and validation come from a Pydantic model.

    The input is validated (and `precheck` run) before approval is requested,
    and validated again when the tool runs.
    """

    async def run(ctx: ToolContext, raw: dict[str, Any]) -> ToolOutput:
        return await handler(ctx, input_model.model_validate(raw))

    async def check(ctx: ToolContext, raw: dict[str, Any]) -> None:
        data = input_model.model_validate(raw)
        if precheck is not None:
            await precheck(ctx, data)

    return Tool(
        name=name,
        description=description,
        input_schema=input_model.model_json_schema(),
        handler=run,
        requires_approval=requires_approval,
        check=check,
    )


def to_json(value: Any) -> str:
    """Serialize models, lists of models, dates and decimals for a tool result."""
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    if isinstance(value, list):
        value = [v.model_dump(mode="json") if isinstance(v, BaseModel) else v for v in value]
    return json.dumps(value, default=str)
