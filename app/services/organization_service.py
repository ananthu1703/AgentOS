from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import is_unique_violation
from app.models import ActorType, Membership, Organization, OrgRole, User
from app.schemas.organization import MemberAdd, MemberRead
from app.schemas.user import UserOrganization
from app.services import audit_service
from app.services.auth_service import get_user_by_email
from app.services.errors import ConflictError, NotFoundError


async def get_membership(
    session: AsyncSession, user_id: UUID, organization_id: UUID
) -> Membership | None:
    result = await session.exec(
        select(Membership).where(
            Membership.user_id == user_id, Membership.organization_id == organization_id
        )
    )
    return result.first()


async def list_user_organizations(
    session: AsyncSession, user_id: UUID
) -> list[UserOrganization]:
    result = await session.exec(
        select(Membership, Organization)
        .join(Organization, col(Organization.id) == Membership.organization_id)
        .where(Membership.user_id == user_id)
        .order_by(col(Membership.created_at))
    )
    return [
        UserOrganization(
            organization_id=org.id, organization_name=org.name, role=membership.role
        )
        for membership, org in result.all()
    ]


async def list_members(session: AsyncSession, organization_id: UUID) -> list[MemberRead]:
    result = await session.exec(
        select(Membership, User)
        .join(User, col(User.id) == Membership.user_id)
        .where(Membership.organization_id == organization_id)
        .order_by(col(Membership.created_at))
    )
    return [_to_member_read(membership, user) for membership, user in result.all()]


async def add_member(
    session: AsyncSession, organization_id: UUID, actor_id: UUID, data: MemberAdd
) -> MemberRead:
    user = await get_user_by_email(session, data.email)
    if user is None:
        raise NotFoundError("No registered user with this email")
    if await get_membership(session, user.id, organization_id) is not None:
        raise ConflictError("User is already a member of this organization")

    membership = Membership(user_id=user.id, organization_id=organization_id, role=data.role)
    session.add(membership)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        action="member.added",
        resource_type="user",
        resource_id=user.id,
        details={"email": user.email, "role": data.role},
    )
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if is_unique_violation(exc):
            raise ConflictError("User is already a member of this organization") from None
        raise
    return _to_member_read(membership, user)


async def update_member_role(
    session: AsyncSession,
    organization_id: UUID,
    actor_id: UUID,
    user_id: UUID,
    role: OrgRole,
) -> MemberRead:
    result = await session.exec(
        select(Membership, User)
        .join(User, col(User.id) == Membership.user_id)
        .where(Membership.organization_id == organization_id, Membership.user_id == user_id)
    )
    row = result.first()
    if row is None:
        raise NotFoundError("Member not found")
    membership, user = row

    old_role = OrgRole(membership.role)
    if old_role == OrgRole.ADMIN and role != OrgRole.ADMIN:
        if await _lock_and_count_admins(session, organization_id) <= 1:
            raise ConflictError("An organization must keep at least one admin")

    membership.role = role
    session.add(membership)
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        action="member.role_changed",
        resource_type="user",
        resource_id=user.id,
        details={"email": user.email, "from": old_role, "to": role},
    )
    await session.commit()
    return _to_member_read(membership, user)


async def _lock_and_count_admins(session: AsyncSession, organization_id: UUID) -> int:
    """Count admins while row-locking them until commit.

    Without the lock, two admins demoting each other at the same moment would
    both see "2 admins" and leave the organization with none.
    """
    result = await session.exec(
        select(Membership.id)
        .where(Membership.organization_id == organization_id, Membership.role == OrgRole.ADMIN)
        .with_for_update()
    )
    return len(result.all())


def _to_member_read(membership: Membership, user: User) -> MemberRead:
    return MemberRead(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=membership.role,
        joined_at=membership.created_at,
    )
