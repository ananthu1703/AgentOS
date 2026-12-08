from pydantic import Field

from app.agents.tools.base import StrictInput, ToolContext, ToolOutput, pydantic_tool
from app.services import document_service


class SearchDocumentsInput(StrictInput):
    query: str = Field(
        description=(
            "Keywords to search for, e.g. 'late payment reminder schedule'. "
            "Use the words the document would likely contain."
        )
    )


async def _search_documents(ctx: ToolContext, data: SearchDocumentsInput) -> ToolOutput:
    hits = await document_service.search_chunks(ctx.session, ctx.organization_id, data.query)
    if not hits:
        return "No matching passages found. Try different or fewer keywords."
    # search_result blocks let Claude cite the exact passages it used.
    return [
        {
            "type": "search_result",
            "source": f"doc://{hit.document_id}#chunk-{hit.chunk_index}",
            "title": hit.document_title + (f" (page {hit.page})" if hit.page else ""),
            "content": [{"type": "text", "text": hit.content}],
            "citations": {"enabled": True},
        }
        for hit in hits
    ]


SEARCH_DOCUMENTS = pydantic_tool(
    name="search_documents",
    description=(
        "Full-text search over the organization's documents (policies, contracts, "
        "handbooks...). Returns the best-matching passages, which you can cite. "
        "Search several times with different keywords if the first results miss."
    ),
    input_model=SearchDocumentsInput,
    handler=_search_documents,
)
