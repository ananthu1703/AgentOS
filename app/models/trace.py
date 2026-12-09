from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class TraceSpan(SQLModel, table=True):
    """One OpenTelemetry span of an agent run, stored for the run page's trace view.

    Written by app/observability.py's exporter; the same spans can also go to any
    OTLP backend (Jaeger, Langfuse, ...).
    """

    __tablename__ = "trace_spans"  # type: ignore[assignment]

    span_id: str = Field(primary_key=True, max_length=16)  # hex, as OpenTelemetry prints it
    trace_id: str = Field(max_length=32, index=True)
    parent_span_id: str | None = Field(default=None, max_length=16)
    run_id: UUID = Field(foreign_key="agent_runs.id", ondelete="CASCADE", index=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE")
    name: str = Field(max_length=200)  # e.g. "invoke_agent research", "chat gpt-oss-120b"
    kind: str = Field(max_length=30)  # run | agent | llm | tool
    status: str = Field(default="ok", sa_type=String(10))  # type: ignore[call-overload]
    start_time: datetime = Field(sa_type=DateTime(timezone=True))  # type: ignore[call-overload]
    end_time: datetime = Field(sa_type=DateTime(timezone=True))  # type: ignore[call-overload]
    attributes: dict[str, Any] = Field(default_factory=dict, sa_type=JSONB)  # type: ignore[call-overload]
