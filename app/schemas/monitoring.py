from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel

from app.schemas.evaluation import EvaluationRead


class RunStats(BaseModel):
    total: int
    completed: int
    failed: int
    awaiting_approval: int
    in_progress: int  # queued or running
    success_rate: float | None  # completed / (completed + failed)
    avg_duration_seconds: float | None  # completed runs, including time waiting for approval


class UsageStats(BaseModel):
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cost_usd: Decimal
    avg_latency_ms: float | None
    p95_latency_ms: float | None


class AgentStats(BaseModel):
    agent_name: str
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    avg_latency_ms: float | None
    p95_latency_ms: float | None
    tool_calls: int
    failed_tool_calls: int


class ToolStats(BaseModel):
    tool_name: str
    calls: int
    failed: int
    approved: int
    rejected: int


class ApprovalStats(BaseModel):
    requested: int
    approved: int
    rejected: int
    pending: int
    median_decision_seconds: float | None  # from the request to the human decision


class DailyStats(BaseModel):
    day: date
    runs: int
    failed: int
    tokens: int
    cost_usd: Decimal


class MonitoringSummary(BaseModel):
    """The organization's agent activity over the last `days` days (evaluations excluded)."""

    days: int
    since: datetime
    runs: RunStats
    usage: UsageStats
    agents: list[AgentStats]
    tools: list[ToolStats]
    approvals: ApprovalStats
    daily: list[DailyStats]
    latest_evaluation: EvaluationRead | None
