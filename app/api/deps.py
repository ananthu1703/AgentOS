"""Shared request dependencies: who is calling, and in which organization."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.db import SessionDep
from app.models import OrgRole, User
from app.security import decode_access_token
from app.services import organization_service

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token")


async def get_current_user(
    token: Annotated[str, Depends(oauth2_scheme)], session: SessionDep
) -> User:
    user_id = decode_access_token(token)
    user = await session.get(User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


@dataclass(frozen=True)
class OrgContext:
    """The authenticated user acting inside one organization."""

    user: User
    organization_id: UUID
    role: OrgRole


async def get_org_context(
    user: CurrentUserDep,
    session: SessionDep,
    x_organization_id: Annotated[UUID, Header(description="Organization to act in")],
) -> OrgContext:
    # Membership is checked on every request (not stored in the token), so
    # removing someone from an org or changing their role takes effect at once.
    membership = await organization_service.get_membership(session, user.id, x_organization_id)
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this organization",
        )
    return OrgContext(user=user, organization_id=x_organization_id, role=OrgRole(membership.role))


OrgContextDep = Annotated[OrgContext, Depends(get_org_context)]


def require_role(minimum: OrgRole):  # noqa: ANN201 - returns a dependency
    """Dependency factory: allow only members with `minimum` role or higher."""

    async def check_role(ctx: OrgContextDep) -> OrgContext:
        if ctx.role.rank < minimum.rank:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires the '{minimum}' role or higher",
            )
        return ctx

    return check_role


AdminContextDep = Annotated[OrgContext, Depends(require_role(OrgRole.ADMIN))]
