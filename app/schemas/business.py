from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models import InvoiceStatus, TicketPriority, TicketStatus


class _Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CustomerRead(_Read):
    id: UUID
    name: str
    email: str
    company: str | None
    created_at: datetime


class InvoiceRead(_Read):
    id: UUID
    customer_id: UUID
    number: str
    amount: Decimal
    currency: str
    issued_on: date
    due_on: date
    status: InvoiceStatus
    paid_on: date | None


class SupportTicketRead(_Read):
    id: UUID
    customer_id: UUID
    subject: str
    description: str
    status: TicketStatus
    priority: TicketPriority
    notes: str | None
    created_at: datetime


class OutboxEmailRead(_Read):
    id: UUID
    run_id: UUID | None
    to: str
    subject: str
    body: str
    status: str
    approved_by_id: UUID | None
    created_at: datetime


class DocumentRead(_Read):
    id: UUID
    title: str
    filename: str
    content_type: str
    char_count: int
    chunk_count: int
    injection_warning: str | None  # the suspicious passage, if it looks like a prompt injection
    uploaded_by_id: UUID | None
    created_at: datetime
