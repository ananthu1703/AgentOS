"""Company documents: text extraction, chunking, embeddings and hybrid search.

Search is hybrid retrieval, inside Postgres plus two small local models:
1. keyword search (full-text, a GIN-indexed tsvector per chunk) finds exact
   terms such as "INV-1002";
2. semantic search (pgvector, cosine distance between embeddings) finds
   passages that say the same thing in other words ("money back" -> "refunded");
3. the two rankings are merged with reciprocal rank fusion (RRF);
4. a cross-encoder reranker reads the question with each candidate and decides
   the final order.
"""

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from asyncer import asyncify
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import func, literal_column
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import ActorType, Document, DocumentChunk
from app.services import audit_service, embeddings, security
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
        # Flagged on upload, so admins see it in the document list before any agent reads it.
        injection_warning=security.scan_for_injection("\n\n".join(c.text for c in chunks)),
    )
    vectors = await embeddings.embed_passages([embeddings.passage_text(title, c.text) for c in chunks])
    session.add(document)
    await session.flush()  # the document row must exist before its chunks
    session.add_all(
        DocumentChunk(
            document_id=document.id,
            organization_id=organization_id,
            chunk_index=i,
            page=chunk.number,
            content=chunk.text,
            embedding=vector,
        )
        for i, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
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
    if document.injection_warning:
        audit_service.record_event(
            session,
            organization_id=organization_id,
            actor_type=ActorType.SYSTEM,
            actor_id=None,
            action="security.injection_detected",
            resource_type="document",
            resource_id=document.id,
            details={"title": title, "passage": document.injection_warning},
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


# How many candidates each retriever contributes, and the RRF constant (60 is the usual choice).
CANDIDATES = 20
RRF_K = 60
# Vector search always returns *something*, even when nothing is relevant, and the
# any-word keyword fallback matches on common words. So unless a passage contains
# all the query's words, it must score at least this with the reranker (ms-marco
# logits). Tuned on the demo documents: answers scored -7 or higher, unrelated
# passages -8 or lower.
MIN_WEAK_MATCH_RELEVANCE = -7.5


@dataclass(frozen=True)
class SearchHit:
    document_id: UUID
    document_title: str
    chunk_index: int
    page: int | None
    content: str
    match: Literal["keyword", "semantic", "both"]  # which retriever(s) found it
    relevance: float  # reranker score: only comparable within one search


async def search_chunks(
    session: AsyncSession, organization_id: UUID, query: str, limit: int = 6
) -> list[SearchHit]:
    """The passages that best answer `query`, best first (hybrid retrieval + reranking)."""
    keyword, all_words = await _keyword_search(session, organization_id, query)
    semantic = await _semantic_search(session, organization_id, query)
    found_by_keyword = {chunk.id for chunk, _ in keyword}
    strong = found_by_keyword if all_words else set()
    found_by_meaning = {chunk.id for chunk, _ in semantic}

    # Reciprocal rank fusion: a passage ranked high by either retriever scores
    # high, and one found by both scores higher. Uses ranks, not raw scores, so
    # the two very different scoring scales don't need calibrating.
    fused: dict[UUID, float] = {}
    candidates: dict[UUID, tuple[DocumentChunk, str]] = {}
    for results in (keyword, semantic):
        for rank, (chunk, title) in enumerate(results):
            fused[chunk.id] = fused.get(chunk.id, 0.0) + 1 / (RRF_K + rank + 1)
            candidates[chunk.id] = (chunk, title)
    shortlist = [candidates[i] for i in sorted(fused, key=fused.__getitem__, reverse=True)[:CANDIDATES]]
    if not shortlist:
        return []

    scores = await embeddings.rerank(
        query, [embeddings.passage_text(title, chunk.content) for chunk, title in shortlist]
    )
    ranked = sorted(
        (
            (score, (chunk, title))
            for score, (chunk, title) in zip(scores, shortlist, strict=True)
            if chunk.id in strong or score >= MIN_WEAK_MATCH_RELEVANCE
        ),
        key=lambda pair: pair[0],
        reverse=True,
    )[:limit]
    return [
        SearchHit(
            document_id=chunk.document_id,
            document_title=title,
            chunk_index=chunk.chunk_index,
            page=chunk.page,
            content=chunk.content,
            match=(
                "both" if chunk.id in found_by_keyword and chunk.id in found_by_meaning
                else "keyword" if chunk.id in found_by_keyword
                else "semantic"
            ),
            relevance=round(score, 3),
        )
        for score, (chunk, title) in ranked
    ]


async def _keyword_search(
    session: AsyncSession, organization_id: UUID, query: str
) -> tuple[list[tuple[DocumentChunk, str]], bool]:
    """Full-text matches: all words first, then any word. Returns (hits, matched all words)."""
    hits = await _full_text(session, organization_id, func.plainto_tsquery("english", query))
    if hits:
        return hits, True
    words = re.findall(r"\w+", query)
    if not words:
        return [], False
    return await _full_text(session, organization_id, func.websearch_to_tsquery("english", " or ".join(words))), False


async def _full_text(session: AsyncSession, organization_id: UUID, tsquery: Any) -> list[tuple[DocumentChunk, str]]:
    vector = literal_column("document_chunks.search_vector")
    rank = func.ts_rank_cd(vector, tsquery)
    result = await session.exec(
        select(DocumentChunk, Document.title)
        .join(Document, col(Document.id) == DocumentChunk.document_id)
        .where(DocumentChunk.organization_id == organization_id, vector.op("@@")(tsquery))
        .order_by(rank.desc(), col(DocumentChunk.chunk_index))
        .limit(CANDIDATES)
    )
    return list(result.all())


async def _semantic_search(
    session: AsyncSession, organization_id: UUID, query: str
) -> list[tuple[DocumentChunk, str]]:
    """Nearest passages by meaning (cosine distance between embeddings)."""
    query_vector = await embeddings.embed_query(query)
    distance = DocumentChunk.embedding.cosine_distance(query_vector)  # type: ignore[union-attr]
    result = await session.exec(
        select(DocumentChunk, Document.title)
        .join(Document, col(Document.id) == DocumentChunk.document_id)
        .where(DocumentChunk.organization_id == organization_id, col(DocumentChunk.embedding).is_not(None))
        .order_by(distance)
        .limit(CANDIDATES)
    )
    return list(result.all())


async def backfill_embeddings(session_factory: async_sessionmaker[AsyncSession], batch_size: int = 64) -> int:
    """Embed chunks that have no embedding yet (e.g. uploaded before semantic search existed)."""
    done = 0
    while True:
        async with session_factory() as session:
            rows = (
                await session.exec(
                    select(DocumentChunk, Document.title)
                    .join(Document, col(Document.id) == DocumentChunk.document_id)
                    .where(col(DocumentChunk.embedding).is_(None))
                    .limit(batch_size)
                )
            ).all()
            if not rows:
                return done
            vectors = await embeddings.embed_passages(
                [embeddings.passage_text(title, chunk.content) for chunk, title in rows]
            )
            for (chunk, _), vector in zip(rows, vectors, strict=True):
                chunk.embedding = vector
                session.add(chunk)
            await session.commit()
            done += len(rows)
