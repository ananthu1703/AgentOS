from fastapi import APIRouter

from app.api.deps import CurrentUserDep
from app.db import SessionDep
from app.schemas.user import CurrentUserRead, UserRead
from app.services import organization_service

router = APIRouter(prefix="/api/v1/users", tags=["users"])


@router.get("/me")
async def read_me(user: CurrentUserDep, session: SessionDep) -> CurrentUserRead:
    """The current user plus every organization they belong to (and their role).

    A frontend calls this after login to know which X-Organization-ID values to offer.
    """
    organizations = await organization_service.list_user_organizations(session, user.id)
    return CurrentUserRead(
        **UserRead.model_validate(user).model_dump(), organizations=organizations
    )
