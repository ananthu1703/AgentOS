from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Form, Response, UploadFile, status

from app.api.deps import AdminContextDep, OrgContextDep
from app.db import SessionDep
from app.schemas.business import DocumentRead
from app.services import document_service

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.post("", status_code=status.HTTP_201_CREATED, max_body_size=MAX_UPLOAD_BYTES)
async def upload_document(
    file: UploadFile,
    ctx: OrgContextDep,
    session: SessionDep,
    title: Annotated[str | None, Form(max_length=300)] = None,
) -> DocumentRead:
    """Upload a .txt, .md or .pdf (max 10 MB). Its text becomes searchable by agents."""
    filename = file.filename or "document"
    document = await document_service.ingest_document(
        session,
        ctx.organization_id,
        title=(title or "").strip() or filename,
        filename=filename,
        data=await file.read(),
        uploaded_by_id=ctx.user.id,
    )
    return DocumentRead.model_validate(document)


@router.get("")
async def list_documents(ctx: OrgContextDep, session: SessionDep) -> list[DocumentRead]:
    documents = await document_service.list_documents(session, ctx.organization_id)
    return [DocumentRead.model_validate(d) for d in documents]


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: UUID, ctx: AdminContextDep, session: SessionDep) -> Response:
    await document_service.delete_document(session, ctx.organization_id, document_id, ctx.user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
