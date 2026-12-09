from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class RunStatus(StrEnum):
    QUEUED = "queued"  # waiting for the background worker (new, or approval decided)
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"  # paused on a sensitive tool call
    COMPLETED = "completed"
    FAILED = "failed"


class InvocationStatus(StrEnum):
    RUNNING = "running"  # includes "paused while waiting for approval"
    COMPLETED = "completed"
    FAILED = "failed"


class ToolCallStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"  # cleared to run (approved by a human, or no approval needed)
    REJECTED = "rejected"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class AgentRun(SQLModel, table=True):
    """One user request handled by the agent system, from start to final answer."""

    __tablename__ = "agent_runs"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    created_by_id: UUID = Field(foreign_key="users.id")
    # Set when the run is a test case of an evaluation (kept out of normal lists).
    evaluation_id: UUID | None = Field(
        default=None, foreign_key="evaluation_runs.id", ondelete="CASCADE", index=True
    )
    request: str = Field(sa_type=Text)  # type: ignore[call-overload]
    status: RunStatus = Field(default=RunStatus.QUEUED, sa_type=String(30))  # type: ignore[call-overload]
    result: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    error: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    created_at: datetime = created_at_field()
    completed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))  # type: ignore[call-overload]


class AgentInvocation(SQLModel, table=True):
    """One agent working on one piece of a run (the orchestrator, or a delegate).

    `messages` is the full Claude conversation for this agent. It is only ever
    appended to, which is what lets a paused run resume exactly where it left
    off, and what the API requires for thinking blocks to stay valid.
    """

    __tablename__ = "agent_invocations"  # type: ignore[assignment]
    __table_args__ = (UniqueConstraint("run_id", "parent_tool_use_id"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    run_id: UUID = Field(foreign_key="agent_runs.id", ondelete="CASCADE", index=True)
    parent_id: UUID | None = Field(default=None, foreign_key="agent_invocations.id")
    # The parent's tool_use block that created this invocation (None for the root).
    parent_tool_use_id: str | None = Field(default=None, max_length=100)
    agent_name: str = Field(max_length=50)
    input: str = Field(sa_type=Text)  # type: ignore[call-overload]
    messages: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSONB)  # type: ignore[call-overload]
    status: InvocationStatus = Field(default=InvocationStatus.RUNNING, sa_type=String(20))  # type: ignore[call-overload]
    result: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    created_at: datetime = created_at_field()


class ToolCall(SQLModel, table=True):
    """Every tool an agent asked to use: its input, approval decision and outcome."""

    __tablename__ = "tool_calls"  # type: ignore[assignment]
    __table_args__ = (UniqueConstraint("invocation_id", "tool_use_id"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    run_id: UUID = Field(foreign_key="agent_runs.id", ondelete="CASCADE", index=True)
    invocation_id: UUID = Field(foreign_key="agent_invocations.id", ondelete="CASCADE")
    tool_use_id: str = Field(max_length=100)
    agent_name: str = Field(max_length=50)
    tool_name: str = Field(max_length=100)
    input: dict[str, Any] = Field(default_factory=dict, sa_type=JSONB)  # type: ignore[call-overload]
    requires_approval: bool = False
    status: ToolCallStatus = Field(sa_type=String(30))  # type: ignore[call-overload]
    output: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    # Set instead of `output` when the tool returned content blocks (e.g. search results).
    output_blocks: list[dict[str, Any]] | None = Field(default=None, sa_type=JSONB)  # type: ignore[call-overload]
    decided_by_id: UUID | None = Field(default=None, foreign_key="users.id")
    decided_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))  # type: ignore[call-overload]
    decision_comment: str | None = Field(default=None, max_length=1000)
    # Set when the tool's output looks like a prompt injection: the suspicious passage.
    security_flag: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    created_at: datetime = created_at_field()


class LLMCall(SQLModel, table=True):
    """One request to the Claude API: tokens, cost and latency (feeds monitoring)."""

    __tablename__ = "llm_calls"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    run_id: UUID = Field(foreign_key="agent_runs.id", ondelete="CASCADE", index=True)
    invocation_id: UUID = Field(foreign_key="agent_invocations.id", ondelete="CASCADE")
    agent_name: str = Field(max_length=50)
    model: str = Field(max_length=100)  # the model that actually served the request
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    # None when the model isn't in our price table.
    cost_usd: Decimal | None = Field(default=None, sa_type=Numeric(12, 6))  # type: ignore[call-overload]
    latency_ms: int
    stop_reason: str | None = Field(default=None, max_length=50)
    request_id: str | None = Field(default=None, max_length=100)
    created_at: datetime = created_at_field()
