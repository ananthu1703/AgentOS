"""Runs the evaluation suite (app/agents/evaluation.py) and stores the scores.

Each test case is a real agent run in the organization, linked to the
evaluation so it stays out of the normal run list. When a run pauses for
approval, every pending action is rejected (nothing is ever sent), and the run
continues so the agents can finish their answer. Then the case is graded.
"""

import logging
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.agents.evaluation import CASES, Check, EvalCase, Observation
from app.agents.judge import Judge, LexicalJudge, LLMJudge
from app.agents.llm import LLMClient
from app.agents.scripted_llm import ScriptedLLM
from app.agents.runtime import execute_run
from app.models import (
    ActorType,
    AgentRun,
    Customer,
    EvaluationResult,
    EvaluationRun,
    EvaluationStatus,
    LLMCall,
    RunStatus,
    ToolCall,
    ToolCallStatus,
)
from app.services import audit_service, run_service
from app.services.errors import ConflictError

logger = logging.getLogger(__name__)

REJECTION_COMMENT = "Evaluation run: rejected automatically, nothing was executed."
# A run normally pauses once; this bounds a misbehaving agent that keeps asking.
MAX_APPROVAL_ROUNDS = 5


async def start_evaluation(session: AsyncSession, organization_id: UUID, user_id: UUID) -> EvaluationRun:
    """Create the evaluation; the caller then runs `run_evaluation` in the background."""
    has_data = (
        await session.exec(
            select(func.count()).select_from(Customer).where(Customer.organization_id == organization_id)
        )
    ).one()
    if not has_data:
        raise ConflictError("Load the demo data first: the evaluation cases use it")
    running = (
        await session.exec(
            select(EvaluationRun.id).where(
                EvaluationRun.organization_id == organization_id,
                EvaluationRun.status == EvaluationStatus.RUNNING,
            )
        )
    ).first()
    if running is not None:
        raise ConflictError("An evaluation is already running")

    evaluation = EvaluationRun(
        organization_id=organization_id, created_by_id=user_id, cases_total=len(CASES)
    )
    session.add(evaluation)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=user_id,
        action="evaluation.started",
        resource_type="evaluation_run",
        resource_id=evaluation.id,
        details={"cases": len(CASES)},
    )
    await session.commit()
    return evaluation


async def run_evaluation(
    evaluation_id: UUID, session_factory: async_sessionmaker[AsyncSession], llm: LLMClient
) -> None:
    """Run every case in turn, then record the summary. Never raises."""
    try:
        for case in CASES:
            await _run_case(evaluation_id, case, session_factory, llm)
        async with session_factory() as session:
            evaluation = await session.get_one(EvaluationRun, evaluation_id)
            results = await _results(session, evaluation_id)
            evaluation.cases_passed = sum(r.passed for r in results)
            evaluation.model = await _models_used(session, evaluation_id)
            evaluation.status = EvaluationStatus.COMPLETED
            evaluation.completed_at = datetime.now(UTC)
            session.add(evaluation)
            await session.commit()
    except Exception as exc:
        logger.exception("Evaluation %s failed", evaluation_id)
        async with session_factory() as session:
            evaluation = await session.get_one(EvaluationRun, evaluation_id)
            evaluation.status = EvaluationStatus.FAILED
            evaluation.error = f"{type(exc).__name__}: {exc}"[:2000]
            evaluation.completed_at = datetime.now(UTC)
            session.add(evaluation)
            await session.commit()


async def _run_case(
    evaluation_id: UUID,
    case: EvalCase,
    session_factory: async_sessionmaker[AsyncSession],
    llm: LLMClient,
) -> None:
    async with session_factory() as session:
        evaluation = await session.get_one(EvaluationRun, evaluation_id)
        organization_id, user_id = evaluation.organization_id, evaluation.created_by_id
        run = AgentRun(
            organization_id=organization_id,
            created_by_id=user_id,
            evaluation_id=evaluation_id,
            request=case.request,
        )
        session.add(run)
        await session.commit()
        run_id = run.id

    await execute_run(run_id, session_factory, llm)
    for _ in range(MAX_APPROVAL_ROUNDS):
        async with session_factory() as session:
            if not await _reject_pending(session, organization_id, run_id, user_id):
                break
        await execute_run(run_id, session_factory, llm)

    async with session_factory() as session:
        run = await session.get_one(AgentRun, run_id)
        calls = (
            await session.exec(select(ToolCall).where(ToolCall.run_id == run_id).order_by(col(ToolCall.created_at)))
        ).all()
        observation = Observation(
            # NFKC folds look-alike characters (e.g. narrow no-break spaces) into plain ones,
            # so checks compare what a reader sees, whichever model wrote it.
            status=run.status,
            result=unicodedata.normalize("NFKC", run.result or ""),
            error=run.error,
            tool_calls=list(calls),
            question=case.request,
            judge=_judge_for(llm),
        )
        error = None
        try:
            checks = await case.grade(session, organization_id, observation)
        except Exception as exc:  # a grader bug fails this case, not the whole suite
            logger.exception("Grading '%s' failed", case.name)
            checks, error = [], f"Grading failed: {type(exc).__name__}: {exc}"

        calls_count, input_tokens, output_tokens, cost, latency = (
            await session.exec(
                select(
                    func.count(),
                    func.coalesce(func.sum(LLMCall.input_tokens), 0),
                    func.coalesce(func.sum(LLMCall.output_tokens), 0),
                    func.coalesce(func.sum(LLMCall.cost_usd), 0),
                    func.coalesce(func.sum(LLMCall.latency_ms), 0),
                ).where(LLMCall.run_id == run_id)
            )
        ).one()
        session.add(
            EvaluationResult(
                evaluation_id=evaluation_id,
                case_name=case.name,
                request=case.request,
                run_id=run_id,
                passed=bool(checks) and all(c.passed for c in checks) and error is None,
                checks=[_check_json(c) for c in checks],
                llm_calls=calls_count,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_usd=Decimal(cost),
                model_latency_ms=latency,
                error=error,
            )
        )
        await session.commit()


async def _reject_pending(session: AsyncSession, organization_id: UUID, run_id: UUID, user_id: UUID) -> bool:
    """Reject the run's pending actions. Returns False if the run isn't waiting for any."""
    run = await session.get_one(AgentRun, run_id)
    if run.status != RunStatus.AWAITING_APPROVAL:
        return False
    pending = (
        await session.exec(
            select(ToolCall.id).where(
                ToolCall.run_id == run_id, ToolCall.status == ToolCallStatus.PENDING_APPROVAL
            )
        )
    ).all()
    for call_id in pending:
        await run_service.decide_tool_call(
            session, organization_id, call_id, user_id, approve=False, comment=REJECTION_COMMENT
        )
    return True


def _judge_for(llm: LLMClient) -> Judge:
    """The model that runs the agents also judges them; scripted mode uses a word-overlap stand-in."""
    return LexicalJudge() if isinstance(llm, ScriptedLLM) else LLMJudge(llm)


def _check_json(check: Check) -> dict[str, object]:
    return {"name": check.name, "passed": check.passed, "detail": check.detail}


async def _models_used(session: AsyncSession, evaluation_id: UUID) -> str | None:
    models = (
        await session.exec(
            select(LLMCall.model)
            .join(AgentRun, AgentRun.id == LLMCall.run_id)  # type: ignore[arg-type]
            .where(AgentRun.evaluation_id == evaluation_id)
            .distinct()
        )
    ).all()
    return ", ".join(sorted(models)) or None


async def _results(session: AsyncSession, evaluation_id: UUID) -> Sequence[EvaluationResult]:
    return (
        await session.exec(
            select(EvaluationResult)
            .where(EvaluationResult.evaluation_id == evaluation_id)
            .order_by(col(EvaluationResult.created_at))
        )
    ).all()


async def list_evaluations(
    session: AsyncSession, organization_id: UUID, *, limit: int = 20, offset: int = 0
) -> Sequence[EvaluationRun]:
    return (
        await session.exec(
            select(EvaluationRun)
            .where(EvaluationRun.organization_id == organization_id)
            .order_by(col(EvaluationRun.created_at).desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()


async def get_evaluation(
    session: AsyncSession, organization_id: UUID, evaluation_id: UUID
) -> tuple[EvaluationRun, Sequence[EvaluationResult]] | None:
    evaluation = (
        await session.exec(
            select(EvaluationRun).where(
                EvaluationRun.id == evaluation_id, EvaluationRun.organization_id == organization_id
            )
        )
    ).first()
    if evaluation is None:
        return None
    return evaluation, await _results(session, evaluation_id)
