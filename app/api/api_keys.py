from uuid import UUID

from fastapi import APIRouter, status

from app.api.deps import AdminContextDep
from app.db import SessionDep
from app.schemas.api_key import ApiKeyCreate, ApiKeyCreated, ApiKeyRead
from app.services import api_key_service

router = APIRouter(prefix="/api/v1/api-keys", tags=["api keys"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_api_key(data: ApiKeyCreate, ctx: AdminContextDep, session: SessionDep) -> ApiKeyCreated:
    """Create a key for an MCP client. The response is the only time the key is shown."""
    key, plain = await api_key_service.create_key(session, ctx.organization_id, ctx.user.id, data.name)
    return ApiKeyCreated(**ApiKeyRead.model_validate(key).model_dump(), key=plain)


@router.get("")
async def list_api_keys(ctx: AdminContextDep, session: SessionDep) -> list[ApiKeyRead]:
    return [ApiKeyRead.model_validate(k) for k in await api_key_service.list_keys(session, ctx.organization_id)]


@router.delete("/{key_id}")
async def revoke_api_key(key_id: UUID, ctx: AdminContextDep, session: SessionDep) -> ApiKeyRead:
    """Revoke a key: it stops working immediately (kept in the list for the record)."""
    key = await api_key_service.revoke_key(session, ctx.organization_id, key_id, ctx.user.id)
    return ApiKeyRead.model_validate(key)
