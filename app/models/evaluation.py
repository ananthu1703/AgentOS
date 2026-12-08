from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class EvaluationStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class EvaluationRun(SQLModel, table=True):
    """One run of the evaluation suite: every test case, scored automatically."""

    __tablename__ = "evaluation_runs"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    created_by_id: UUID = Field(foreign_key="users.id")
    status: EvaluationStatus = Field(default=EvaluationStatus.RUNNING, sa_type=String(20))  # type: ignore[call-overload]
    # The model(s) that served the agents, e.g. "claude-opus-5-5" or "scripted-demo".
    model: str | None = Field(default=None, max_length=200)
    cases_total: int = 0
    cases_passed: int = 0
    error: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    created_at: datetime = created_at_field()
    completed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))  # type: ignore[call-overload]


class EvaluationResult(SQLModel, table=True):
    """How one test case went: each check, and what the run cost."""

    __tablename__ = "evaluation_results"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    evaluation_id: UUID = Field(foreign_key="evaluation_runs.id", ondelete="CASCADE", index=True)
    case_name: str = Field(max_length=100)
    request: str = Field(sa_type=Text)  # type: ignore[call-overload]
    run_id: UUID | None = Field(default=None, foreign_key="agent_runs.id", ondelete="SET NULL")
    passed: bool = False
    # [{"name": ..., "passed": ..., "detail": ...}]
    checks: list[dict[str, Any]] = Field(default_factory=list, sa_type=JSONB)  # type: ignore[call-overload]
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Field(default=Decimal(0), sa_type=Numeric(12, 6))  # type: ignore[call-overload]
    model_latency_ms: int = 0  # time spent waiting for the model, summed over calls
    error: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]
    created_at: datetime = created_at_field()
