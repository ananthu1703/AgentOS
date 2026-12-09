import re
from typing import Literal
from uuid import UUID

from email_validator import EmailNotValidError, validate_email
from pydantic import Field
from sqlmodel import col, select

from app.agents.tools.base import StrictInput, ToolContext, ToolError, ToolOutput, pydantic_tool, to_json
from app.models import (
    ActorType,
    Customer,
    Membership,
    OutboxEmail,
    SupportTicket,
    TicketPriority,
    TicketStatus,
    ToolCall,
    ToolCallStatus,
    User,
)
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


_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)


def _valid_address(address: str) -> str:
    try:
        return str(validate_email(address, check_deliverability=False).normalized)
    except EmailNotValidError as exc:
        raise ToolError(f"'{address}' is not a valid email address") from exc


async def _known_addresses(ctx: ToolContext) -> set[str]:
    customers = await ctx.session.exec(
        select(Customer.email).where(Customer.organization_id == ctx.organization_id)
    )
    members = await ctx.session.exec(
        select(User.email)
        .join(Membership, col(Membership.user_id) == User.id)
        .where(Membership.organization_id == ctx.organization_id)
    )
    return {email.lower() for email in [*customers.all(), *members.all()]}


async def _check_email(ctx: ToolContext, data: SendEmailInput) -> None:
    """Before a human sees it: problems a reviewer would always reject."""
    to = _valid_address(data.to)
    if not data.subject.strip() or not data.body.strip():
        raise ToolError("Subject and body must not be empty")
    if to.lower() not in await _known_addresses(ctx):
        # Containment for prompt injection: even a fooled agent can't send data to
        # an address an attacker planted in a document or ticket.
        raise ToolError(
            f"{to} is not a known customer or team member. Emails can only go to addresses "
            "in the customer records or to people in this organization."
        )
    if _UUID.search(f"{data.subject} {data.body}"):
        raise ToolError(
            "Customer emails must not contain internal ids (uuids). Refer to invoices by "
            "their number (e.g. INV-1001) and to people by name."
        )
    earlier = (
        await ctx.session.exec(
            select(ToolCall.input).where(
                ToolCall.run_id == ctx.run_id,
                ToolCall.tool_name == "send_email",
                col(ToolCall.status).not_in([ToolCallStatus.FAILED, ToolCallStatus.REJECTED]),
            )
        )
    ).all()
    for email in earlier:
        if email.get("to", "").strip().lower() == to.lower() and email.get("subject", "").strip() == data.subject.strip():
            raise ToolError(
                f"An email to {to} with this subject was already proposed in this run. "
                "Send each email only once."
            )


async def _send_email(ctx: ToolContext, data: SendEmailInput) -> ToolOutput:
    to = _valid_address(data.to)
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
    precheck=_check_email,
)


class UpdateTicketInput(StrictInput):
    ticket_id: str = Field(description="The support ticket's id (uuid).")
    status: Literal["open", "pending", "resolved", "unchanged"]
    priority: Literal["low", "normal", "high", "urgent", "unchanged"]
    note: str = Field(description="Internal note to append to the ticket. Empty string for none.")


async def _find_ticket(ctx: ToolContext, data: UpdateTicketInput) -> SupportTicket:
    try:
        ticket_id = UUID(data.ticket_id)
    except ValueError as exc:
        raise ToolError("ticket_id must be the ticket's uuid") from exc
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
    return ticket


async def _check_ticket_update(ctx: ToolContext, data: UpdateTicketInput) -> None:
    await _find_ticket(ctx, data)
    if data.status == "unchanged" and data.priority == "unchanged" and not data.note.strip():
        raise ToolError("Nothing to change: set a status, a priority or a note")


async def _update_ticket(ctx: ToolContext, data: UpdateTicketInput) -> ToolOutput:
    ticket = await _find_ticket(ctx, data)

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
    precheck=_check_ticket_update,
)
