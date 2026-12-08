"""Company documents: text extraction, chunking and full-text search.

Search uses Postgres full-text search (a GIN-indexed tsvector per chunk).
It needs no extra service or API key. Swapping in vector search later only
changes `search_chunks`.
"""

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from asyncer import asyncify
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import func, literal_column
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import ActorType, Document, DocumentChunk
from app.services import audit_service
from app.services.errors import NotFoundError, ServiceError

CHUNK_TARGET_CHARS = 1200
SUPPORTED_TYPES = {".txt": "text/plain", ".md": "text/markdown", ".pdf": "application/pdf"}


class UnsupportedDocumentError(ServiceError):
    pass


@dataclass(frozen=True)
class Page:
    number: int | None  # None for formats without pages
    text: str


def extract_pages(filename: str, data: bytes) -> tuple[str, list[Page]]:
    """Return (content_type, pages). Raises UnsupportedDocumentError."""
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    content_type = SUPPORTED_TYPES.get(suffix)
    if content_type is None:
        raise UnsupportedDocumentError("Supported file types: .txt, .md, .pdf")
    if content_type == "application/pdf":
        try:
            reader = PdfReader(io.BytesIO(data))
            pages = [Page(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
        except (PdfReadError, ValueError) as exc:
            raise UnsupportedDocumentError("Could not read this PDF") from exc
    else:
        try:
            pages = [Page(None, data.decode("utf-8"))]
        except UnicodeDecodeError as exc:
            raise UnsupportedDocumentError("Text files must be UTF-8") from exc
    if not any(page.text.strip() for page in pages):
        raise UnsupportedDocumentError("No text found (scanned PDFs are not supported yet)")
    return content_type, pages


def chunk_pages(pages: list[Page]) -> list[Page]:
    """Split pages into ~CHUNK_TARGET_CHARS passages along paragraph boundaries."""
    chunks: list[Page] = []
    for page in pages:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", page.text) if p.strip()]
        current = ""
        for paragraph in paragraphs:
            # Very long paragraphs are split on sentence boundaries.
            pieces = (
                re.split(r"(?<=[.!?])\s+", paragraph)
                if len(paragraph) > CHUNK_TARGET_CHARS
                else [paragraph]
            )
            for piece in pieces:
                if current and len(current) + len(piece) + 2 > CHUNK_TARGET_CHARS:
                    chunks.append(Page(page.number, current))
                    current = ""
                current = f"{current}\n\n{piece}" if current else piece
        if current:
            chunks.append(Page(page.number, current))
    return chunks


async def ingest_document(
    session: AsyncSession,
    organization_id: UUID,
    *,
    title: str,
    filename: str,
    data: bytes,
    uploaded_by_id: UUID | None,
) -> Document:
    # PDF parsing is CPU-bound: run it off the event loop.
    content_type, pages = await asyncify(extract_pages)(filename, data)
    chunks = chunk_pages(pages)
    document = Document(
        organization_id=organization_id,
        uploaded_by_id=uploaded_by_id,
        title=title,
        filename=filename,
        content_type=content_type,
        char_count=sum(len(c.text) for c in chunks),
        chunk_count=len(chunks),
    )
    session.add(document)
    await session.flush()  # the document row must exist before its chunks
    session.add_all(
        DocumentChunk(
            document_id=document.id,
            organization_id=organization_id,
            chunk_index=i,
            page=chunk.number,
            content=chunk.text,
        )
        for i, chunk in enumerate(chunks)
    )
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER if uploaded_by_id else ActorType.SYSTEM,
        actor_id=uploaded_by_id,
        action="document.uploaded",
        resource_type="document",
        resource_id=document.id,
        details={"title": title, "filename": filename, "chunks": len(chunks)},
    )
    await session.commit()
    return document


async def list_documents(session: AsyncSession, organization_id: UUID) -> Sequence[Document]:
    return (
        await session.exec(
            select(Document)
            .where(Document.organization_id == organization_id)
            .order_by(col(Document.created_at).desc())
        )
    ).all()


async def delete_document(
    session: AsyncSession, organization_id: UUID, document_id: UUID, actor_id: UUID
) -> None:
    document = (
        await session.exec(
            select(Document).where(
                Document.id == document_id, Document.organization_id == organization_id
            )
        )
    ).first()
    if document is None:
        raise NotFoundError("Document not found")
    await session.delete(document)  # chunks are removed by ON DELETE CASCADE
    audit_service.record_event(
        session,
        organization_id=organization_id,
        actor_type=ActorType.USER,
        actor_id=actor_id,
        action="document.deleted",
        resource_type="document",
        resource_id=document_id,
        details={"title": document.title},
    )
    await session.commit()


@dataclass(frozen=True)
class SearchHit:
    document_id: UUID
    document_title: str
    chunk_index: int
    page: int | None
    content: str


async def search_chunks(
    session: AsyncSession, organization_id: UUID, query: str, limit: int = 8
) -> list[SearchHit]:
    """Best-matching passages. Tries all words first, then any word."""
    hits = await _search(session, organization_id, func.plainto_tsquery("english", query), limit)
    if not hits:
        words = re.findall(r"\w+", query)
        if words:
            any_word = func.websearch_to_tsquery("english", " or ".join(words))
            hits = await _search(session, organization_id, any_word, limit)
    return hits


async def _search(session: AsyncSession, organization_id: UUID, tsquery, limit: int) -> list[SearchHit]:  # noqa: ANN001
    vector = literal_column("document_chunks.search_vector")
    rank = func.ts_rank_cd(vector, tsquery)
    result = await session.exec(
        select(DocumentChunk, Document.title)
        .join(Document, col(Document.id) == DocumentChunk.document_id)
        .where(DocumentChunk.organization_id == organization_id, vector.op("@@")(tsquery))
        .order_by(rank.desc(), col(DocumentChunk.chunk_index))
        .limit(limit)
    )
    return [
        SearchHit(
            document_id=chunk.document_id,
            document_title=title,
            chunk_index=chunk.chunk_index,
            page=chunk.page,
            content=chunk.content,
        )
        for chunk, title in result.all()
    ]
