from uuid import UUID

from fastapi import APIRouter, status

from app.api.deps import AdminContextDep, OrgContextDep
from app.db import SessionDep
from app.schemas.organization import MemberAdd, MemberRead, MemberRoleUpdate
from app.services import organization_service

router = APIRouter(prefix="/api/v1/members", tags=["members"])


@router.get("")
async def list_members(ctx: OrgContextDep, session: SessionDep) -> list[MemberRead]:
    return await organization_service.list_members(session, ctx.organization_id)


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_member(data: MemberAdd, ctx: AdminContextDep, session: SessionDep) -> MemberRead:
    return await organization_service.add_member(
        session, ctx.organization_id, ctx.user.id, data
    )


@router.patch("/{user_id}")
async def update_member_role(
    user_id: UUID, data: MemberRoleUpdate, ctx: AdminContextDep, session: SessionDep
) -> MemberRead:
    return await organization_service.update_member_role(
        session, ctx.organization_id, ctx.user.id, user_id, data.role
    )
