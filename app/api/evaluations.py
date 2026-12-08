from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status

from app.api.deps import AdminContextDep, OrgContextDep
from app.db import SessionDep
from app.schemas.evaluation import EvaluationDetail, EvaluationRead, EvaluationResultRead
from app.services import evaluation_service

router = APIRouter(prefix="/api/v1/evaluations", tags=["evaluations"])


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def start_evaluation(
    ctx: AdminContextDep, session: SessionDep, request: Request, background_tasks: BackgroundTasks
) -> EvaluationRead:
    """Run every test case through the agents and score the results. Poll GET /evaluations/{id}."""
    evaluation = await evaluation_service.start_evaluation(session, ctx.organization_id, ctx.user.id)
    background_tasks.add_task(
        evaluation_service.run_evaluation,
        evaluation.id,
        request.app.state.session_factory,
        request.app.state.llm,
    )
    return EvaluationRead.model_validate(evaluation)


@router.get("")
async def list_evaluations(
    ctx: OrgContextDep,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[EvaluationRead]:
    evaluations = await evaluation_service.list_evaluations(
        session, ctx.organization_id, limit=limit, offset=offset
    )
    return [EvaluationRead.model_validate(e) for e in evaluations]


@router.get("/{evaluation_id}")
async def get_evaluation(evaluation_id: UUID, ctx: OrgContextDep, session: SessionDep) -> EvaluationDetail:
    found = await evaluation_service.get_evaluation(session, ctx.organization_id, evaluation_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation not found")
    evaluation, results = found
    return EvaluationDetail(
        **EvaluationRead.model_validate(evaluation).model_dump(),
        results=[EvaluationResultRead.model_validate(r) for r in results],
    )
