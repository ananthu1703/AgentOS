from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.db import is_unique_violation
from app.models import ActorType, Membership, Organization, OrgRole, User
from app.schemas.auth import RegisterRequest
from app.security import hash_password, verify_password
from app.services import audit_service
from app.services.errors import ConflictError


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    result = await session.exec(select(User).where(User.email == email.lower()))
    return result.first()


async def register(session: AsyncSession, data: RegisterRequest) -> User:
    """Create a user, a new organization, and make the user its admin."""
    if await get_user_by_email(session, data.email) is not None:
        raise ConflictError("A user with this email already exists")

    user = User(
        email=data.email,
        full_name=data.full_name,
        hashed_password=await hash_password(data.password),
    )
    organization = Organization(name=data.organization_name)
    membership = Membership(
        user_id=user.id, organization_id=organization.id, role=OrgRole.ADMIN
    )
    try:
        session.add_all([user, organization])
        # Insert the parent rows first: the models declare no ORM relationships,
        # so SQLAlchemy can't infer that membership/audit rows must come after.
        await session.flush()
        session.add(membership)
        audit_service.record_event(
            session,
            organization_id=organization.id,
            actor_type=ActorType.USER,
            actor_id=user.id,
            action="organization.created",
            resource_type="organization",
            resource_id=organization.id,
            details={"name": organization.name, "admin_email": user.email},
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        # Two sign-ups with the same email at the same moment: the unique
        # constraint catches the one the check above missed.
        if is_unique_violation(exc):
            raise ConflictError("A user with this email already exists") from None
        raise
    return user


async def authenticate(session: AsyncSession, email: str, password: str) -> User | None:
    user = await get_user_by_email(session, email)
    # Always run verify_password, even for unknown emails (constant timing).
    password_ok = await verify_password(password, user.hashed_password if user else None)
    if user is None or not password_ok or not user.is_active:
        return None
    return user
