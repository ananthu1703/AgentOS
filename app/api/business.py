"""Read-only views of business data (for the frontend and for checking agent work)."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from sqlmodel import col, select

from app.api.deps import OrgContextDep
from app.db import SessionDep
from app.models import Customer, Invoice, InvoiceStatus, OutboxEmail, SupportTicket, TicketStatus
from app.schemas.business import CustomerRead, InvoiceRead, OutboxEmailRead, SupportTicketRead

router = APIRouter(prefix="/api/v1", tags=["business data"])


@router.get("/customers")
async def list_customers(ctx: OrgContextDep, session: SessionDep) -> list[CustomerRead]:
    rows = await session.exec(
        select(Customer)
        .where(Customer.organization_id == ctx.organization_id)
        .order_by(col(Customer.name))
    )
    return [CustomerRead.model_validate(r) for r in rows.all()]


@router.get("/invoices")
async def list_invoices(
    ctx: OrgContextDep,
    session: SessionDep,
    overdue: Annotated[bool, Query(description="Only unpaid invoices past their due date")] = False,
) -> list[InvoiceRead]:
    query = select(Invoice).where(Invoice.organization_id == ctx.organization_id)
    if overdue:
        query = query.where(
            Invoice.status == InvoiceStatus.UNPAID, Invoice.due_on < datetime.now(UTC).date()
        )
    rows = await session.exec(query.order_by(col(Invoice.due_on)))
    return [InvoiceRead.model_validate(r) for r in rows.all()]


@router.get("/support-tickets")
async def list_support_tickets(
    ctx: OrgContextDep,
    session: SessionDep,
    status_filter: Annotated[TicketStatus | None, Query(alias="status")] = None,
) -> list[SupportTicketRead]:
    query = select(SupportTicket).where(SupportTicket.organization_id == ctx.organization_id)
    if status_filter is not None:
        query = query.where(SupportTicket.status == status_filter)
    rows = await session.exec(query.order_by(col(SupportTicket.created_at).desc()))
    return [SupportTicketRead.model_validate(r) for r in rows.all()]


@router.get("/outbox")
async def list_outbox(ctx: OrgContextDep, session: SessionDep) -> list[OutboxEmailRead]:
    """Emails agents have sent (after approval)."""
    rows = await session.exec(
        select(OutboxEmail)
        .where(OutboxEmail.organization_id == ctx.organization_id)
        .order_by(col(OutboxEmail.created_at).desc())
    )
    return [OutboxEmailRead.model_validate(r) for r in rows.all()]
