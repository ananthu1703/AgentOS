"""API keys: how other software (MCP clients such as Claude Desktop or Cursor) uses AgentOS.

A key looks like `agentos_<random>`. Only its SHA-256 hash is stored, so a
database leak doesn't leak usable keys; the key itself is shown once, at
creation. (A fast hash is fine here: keys are long random strings, not
passwords people choose.)
"""

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import ActorType, ApiKey, Membership, OrgRole
from app.services import audit_service
from app.services.errors import NotFoundError

PREFIX = "agentos_"


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def create_key(session: AsyncSession, organization_id: UUID, user_id: UUID, name: str) -> tuple[ApiKey, str]:
    """Returns the stored key and the plain key (shown to the user once)."""
    plain = PREFIX + secrets.token_urlsafe(32)
    key = ApiKey(
        organization_id=organization_id, user_id=user_id, name=name, prefix=plain[:14], key_hash=_hash(plain)
    )
    session.add(key)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=user_id,
        action="api_key.created",
        resource_type="api_key",
        resource_id=key.id,
        details={"name": name, "prefix": key.prefix},
    )
    await session.commit()
    return key, plain


async def list_keys(session: AsyncSession, organization_id: UUID) -> Sequence[ApiKey]:
    return (
        await session.exec(
            select(ApiKey).where(ApiKey.organization_id == organization_id).order_by(col(ApiKey.created_at).desc())
        )
    ).all()


async def revoke_key(session: AsyncSession, organization_id: UUID, key_id: UUID, actor_id: UUID) -> ApiKey:
    key = (
        await session.exec(select(ApiKey).where(ApiKey.id == key_id, ApiKey.organization_id == organization_id))
    ).first()
    if key is None:
        raise NotFoundError("API key not found")
    if key.revoked_at is None:
        key.revoked_at = datetime.now(UTC)
        session.add(key)
        audit_service.record_event(
            session,
            organization_id=organization_id,
            actor_type=ActorType.USER,
            actor_id=actor_id,
            action="api_key.revoked",
            resource_type="api_key",
            resource_id=key.id,
            details={"name": key.name, "prefix": key.prefix},
        )
        await session.commit()
    return key


@dataclass(frozen=True)
class Principal:
    """Who a request acts as."""

    organization_id: UUID
    user_id: UUID
    role: OrgRole
    key_id: UUID


async def authenticate(session: AsyncSession, plain: str) -> Principal | None:
    """The key's user and organization, if the key is valid and the user is still a member."""
    if not plain.startswith(PREFIX):
        return None
    key = (await session.exec(select(ApiKey).where(ApiKey.key_hash == _hash(plain)))).first()
    if key is None or key.revoked_at is not None:
        return None
    membership = (
        await session.exec(
            select(Membership).where(
                Membership.user_id == key.user_id, Membership.organization_id == key.organization_id
            )
        )
    ).first()
    if membership is None:  # the user left the organization: the key stops working
        return None
    key.last_used_at = datetime.now(UTC)
    session.add(key)
    await session.commit()
    return Principal(key.organization_id, key.user_id, OrgRole(membership.role), key.id)
