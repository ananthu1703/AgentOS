from typing import Literal
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from pydantic import Field
from sqlmodel import select

from app.agents.tools.base import StrictInput, ToolContext, ToolError, ToolOutput, pydantic_tool, to_json
from app.models import ActorType, OutboxEmail, SupportTicket, TicketPriority, TicketStatus
from app.services import audit_service


def _agent_details(ctx: ToolContext) -> dict[str, str | None]:
    return {
        "agent": ctx.agent_name,
        "run_id": str(ctx.run_id),
        "approved_by": str(ctx.approved_by_id) if ctx.approved_by_id else None,
    }


class SendEmailInput(StrictInput):
    to: str = Field(description="Recipient email address.")  # validated in the handler
    subject: str = Field(description="Email subject line.")
    body: str = Field(description="Plain-text email body, complete and ready to send.")


async def _send_email(ctx: ToolContext, data: SendEmailInput) -> ToolOutput:
    try:
        to = validate_email(data.to, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise ToolError(f"'{data.to}' is not a valid email address") from exc
    if not data.subject.strip() or not data.body.strip():
        raise ToolError("Subject and body must not be empty")

    email = OutboxEmail(
        organization_id=ctx.organization_id,
        run_id=ctx.run_id,
        to=str(to),
        subject=data.subject[:300],
        body=data.body,
        approved_by_id=ctx.approved_by_id,
    )
    ctx.session.add(email)
    audit_service.record_event(
        ctx.session,
        organization_id=ctx.organization_id,
        actor_type=ActorType.AGENT,
        actor_id=ctx.invocation_id,
        action="email.sent",
        resource_type="outbox_email",
        resource_id=email.id,
        details={"to": email.to, "subject": email.subject, **_agent_details(ctx)},
    )
    await ctx.session.commit()
    return to_json({"status": "accepted", "outbox_id": str(email.id), "to": email.to})


SEND_EMAIL = pydantic_tool(
    name="send_email",
    description=(
        "Send an email to a customer. A human reviews the exact email (recipient, subject, "
        "body) and must approve it before it is sent; if they reject it you will be told why."
    ),
    input_model=SendEmailInput,
    handler=_send_email,
    requires_approval=True,
)


class UpdateTicketInput(StrictInput):
    ticket_id: str = Field(description="The support ticket's id (uuid).")
    status: Literal["open", "pending", "resolved", "unchanged"]
    priority: Literal["low", "normal", "high", "urgent", "unchanged"]
    note: str = Field(description="Internal note to append to the ticket. Empty string for none.")


async def _update_ticket(ctx: ToolContext, data: UpdateTicketInput) -> ToolOutput:
    try:
        ticket_id = UUID(data.ticket_id)
    except ValueError as exc:
        raise ToolError("ticket_id must be a uuid") from exc
    ticket = (
        await ctx.session.exec(
            select(SupportTicket).where(
                SupportTicket.id == ticket_id,
                SupportTicket.organization_id == ctx.organization_id,
            )
        )
    ).first()
    if ticket is None:
        raise ToolError("Ticket not found")

    changes: dict[str, str] = {}
    if data.status != "unchanged" and data.status != ticket.status:
        changes["status"] = f"{ticket.status} -> {data.status}"
        ticket.status = TicketStatus(data.status)
    if data.priority != "unchanged" and data.priority != ticket.priority:
        changes["priority"] = f"{ticket.priority} -> {data.priority}"
        ticket.priority = TicketPriority(data.priority)
    if data.note.strip():
        ticket.notes = f"{ticket.notes}\n\n{data.note.strip()}" if ticket.notes else data.note.strip()
        changes["note"] = data.note.strip()[:500]
    if not changes:
        return "No changes were needed."

    ctx.session.add(ticket)
    audit_service.record_event(
        ctx.session,
        organization_id=ctx.organization_id,
        actor_type=ActorType.AGENT,
        actor_id=ctx.invocation_id,
        action="ticket.updated",
        resource_type="support_ticket",
        resource_id=ticket.id,
        details={"changes": changes, **_agent_details(ctx)},
    )
    await ctx.session.commit()
    return to_json({"ticket_id": str(ticket.id), "changes": changes})


UPDATE_TICKET = pydantic_tool(
    name="update_support_ticket",
    description=(
        "Change a support ticket's status and/or priority and/or append an internal note. "
        "Requires human approval."
    ),
    input_model=UpdateTicketInput,
    handler=_update_ticket,
    requires_approval=True,
)
