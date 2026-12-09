from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.models import InvocationStatus, RunStatus, ToolCallStatus


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request: str = Field(min_length=1, max_length=10_000)


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_by_id: UUID
    request: str
    status: RunStatus
    result: str | None
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class InvocationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_id: UUID | None
    agent_name: str
    input: str
    status: InvocationStatus
    result: str | None
    created_at: datetime


class ToolCallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    invocation_id: UUID
    agent_name: str
    tool_name: str
    input: dict[str, Any]
    requires_approval: bool
    status: ToolCallStatus
    output: str | None
    # Set instead of `output` for tools that return content blocks (document search results).
    output_blocks: list[dict[str, Any]] | None
    decided_by_id: UUID | None
    decided_at: datetime | None
    decision_comment: str | None
    security_flag: str | None  # suspicious passage, if the output looked like a prompt injection
    created_at: datetime


class RunUsage(BaseModel):
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    cost_usd: Decimal


class RunDetail(RunRead):
    """Everything that happened in a run: which agents ran, what they did, what it cost."""

    usage: RunUsage
    invocations: list[InvocationRead]
    tool_calls: list[ToolCallRead]


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    comment: str | None = Field(default=None, max_length=1000)


class TraceSpanRead(BaseModel):
    """One OpenTelemetry span of a run (see app/observability.py)."""

    model_config = ConfigDict(from_attributes=True)

    span_id: str
    trace_id: str
    parent_span_id: str | None
    name: str
    kind: str  # run | agent | llm | tool
    status: str  # ok | error
    start_time: datetime
    end_time: datetime
    attributes: dict[str, Any]

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_ms(self) -> int:
        return int((self.end_time - self.start_time).total_seconds() * 1000)
