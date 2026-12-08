from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models import EvaluationStatus


class EvaluationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: EvaluationStatus
    model: str | None
    cases_total: int
    cases_passed: int
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class CheckRead(BaseModel):
    name: str
    passed: bool
    detail: str


class EvaluationResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    case_name: str
    request: str
    run_id: UUID | None
    passed: bool
    checks: list[CheckRead]
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    model_latency_ms: int
    error: str | None


class EvaluationDetail(EvaluationRead):
    results: list[EvaluationResultRead]
