from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Column, Computed, Index, Text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlmodel import Field, SQLModel

from app.models.common import created_at_field


class Document(SQLModel, table=True):
    """A company document the research agent can search (text extracted on upload)."""

    __tablename__ = "documents"  # type: ignore[assignment]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    uploaded_by_id: UUID | None = Field(default=None, foreign_key="users.id", ondelete="SET NULL")
    title: str = Field(max_length=300)
    filename: str = Field(max_length=300)
    content_type: str = Field(max_length=100)
    char_count: int
    chunk_count: int
    created_at: datetime = created_at_field()


class DocumentChunk(SQLModel, table=True):
    """A passage of a document: the unit that search returns and Claude cites."""

    __tablename__ = "document_chunks"  # type: ignore[assignment]
    __table_args__ = (
        Index("ix_document_chunks_search", "search_vector", postgresql_using="gin"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    document_id: UUID = Field(foreign_key="documents.id", ondelete="CASCADE", index=True)
    organization_id: UUID = Field(foreign_key="organizations.id", ondelete="CASCADE", index=True)
    chunk_index: int
    page: int | None = None  # 1-based page number for PDFs
    content: str = Field(sa_type=Text)  # type: ignore[call-overload]
    # Maintained by Postgres itself: always in sync with `content`.
    search_vector: str | None = Field(
        default=None,
        sa_column=Column(
            TSVECTOR, Computed("to_tsvector('english', content)", persisted=True)
        ),
    )
