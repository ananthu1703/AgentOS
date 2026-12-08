"""Business data the agents work with: customers, invoices, support tickets.

The data analyst agent reads these tables with SQL it writes itself, through a
restricted database role (see the "business data" migration).
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import Numeric, String, Text
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class InvoiceStatus(StrEnum):
    UNPAID = "unpaid"  # overdue = unpaid and due_on < today
    PAID = "paid"
    VOID = "void"


class TicketStatus(StrEnum):
    OPEN = "open"
    PENDING = "pending"  # waiting on the customer
    RESOLVED = "resolved"


class TicketPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class Customer(SQLModel, table=True):
    __tablename__ = "customers"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    name: str = Field(max_length=200)
    email: str = Field(max_length=320)
    company: str | None = Field(default=None, max_length=200)
    created_at: datetime = created_at_field()


class Invoice(SQLModel, table=True):
    __tablename__ = "invoices"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    customer_id: UUID = Field(foreign_key="customers.id", ondelete="CASCADE", index=True)
    number: str = Field(max_length=50)
    amount: Decimal = Field(sa_type=Numeric(12, 2))  # type: ignore[call-overload]
    currency: str = Field(default="USD", max_length=3)
    issued_on: date
    due_on: date
    status: InvoiceStatus = Field(default=InvoiceStatus.UNPAID, sa_type=String(20))  # type: ignore[call-overload]
    paid_on: date | None = None
    created_at: datetime = created_at_field()


class SupportTicket(SQLModel, table=True):
    __tablename__ = "support_tickets"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    customer_id: UUID = Field(foreign_key="customers.id", ondelete="CASCADE", index=True)
    subject: str = Field(max_length=300)
    description: str = Field(sa_type=Text)  # type: ignore[call-overload]
    status: TicketStatus = Field(default=TicketStatus.OPEN, sa_type=String(20))  # type: ignore[call-overload]
    priority: TicketPriority = Field(default=TicketPriority.NORMAL, sa_type=String(20))  # type: ignore[call-overload]
    notes: str | None = Field(default=None, sa_type=Text)  # type: ignore[call-overload]  # internal notes, appended
    created_at: datetime = created_at_field()


class OutboxEmail(SQLModel, table=True):
    """Emails the workflow agent sent (after approval). No email provider is
    connected yet, so they wait here with status `pending_delivery`."""

    __tablename__ = "outbox_emails"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    run_id: UUID | None = Field(default=None, foreign_key="agent_runs.id", ondelete="SET NULL")
    to: str = Field(max_length=320)
    subject: str = Field(max_length=300)
    body: str = Field(sa_type=Text)  # type: ignore[call-overload]
    status: str = Field(default="pending_delivery", max_length=30)
    approved_by_id: UUID | None = Field(default=None, foreign_key="users.id", ondelete="SET NULL")
    created_at: datetime = created_at_field()


class AnalystScope(SQLModel, table=True):
    """Which organization the data analyst's current SQL transaction may see.

    The app inserts a row (keyed by the Postgres backend pid) inside the
    transaction that runs the agent's query, and rolls it back afterwards, so
    rows never persist. Row-level security reads it through a SECURITY DEFINER
    function; the analyst role itself has no access to this table, so a query
    can't change its own scope (unlike a session setting, which any role can set).
    """

    __tablename__ = "analyst_scopes"  # type: ignore[assignment]

    backend_pid: int = Field(primary_key=True)
    organization_id: UUID
