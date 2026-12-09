"""Database table models.

Every table model must be imported here so Alembic sees it in
`SQLModel.metadata` when generating migrations.
"""

from app.models.agent import (
    AgentInvocation,
    AgentRun,
    InvocationStatus,
    LLMCall,
    RunStatus,
    ToolCall,
    ToolCallStatus,
)
from app.models.api_key import ApiKey
from app.models.audit import ActorType, AuditEvent
from app.models.business import (
    AnalystScope,
    Customer,
    Invoice,
    InvoiceStatus,
    OutboxEmail,
    SupportTicket,
    TicketPriority,
    TicketStatus,
)
from app.models.document import Document, DocumentChunk
from app.models.evaluation import EvaluationResult, EvaluationRun, EvaluationStatus
from app.models.mcp import McpServer
from app.models.task import Task, TaskStatus
from app.models.trace import TraceSpan
from app.models.user import Membership, Organization, OrgRole, User

__all__ = [
    "AgentInvocation",
    "AgentRun",
    "InvocationStatus",
    "LLMCall",
    "RunStatus",
    "ToolCall",
    "ToolCallStatus",
    "ActorType",
    "ApiKey",
    "AnalystScope",
    "AuditEvent",
    "Customer",
    "Document",
    "EvaluationResult",
    "EvaluationRun",
    "EvaluationStatus",
    "DocumentChunk",
    "Invoice",
    "InvoiceStatus",
    "McpServer",
    "OutboxEmail",
    "SupportTicket",
    "TicketPriority",
    "TicketStatus",
    "Membership",
    "OrgRole",
    "Organization",
    "Task",
    "TaskStatus",
    "TraceSpan",
    "User",
]
