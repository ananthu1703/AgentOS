from pydantic import Field

from app.agents.tools.base import StrictInput, ToolContext, ToolOutput, pydantic_tool
from app.services import document_service


class SearchDocumentsInput(StrictInput):
    query: str = Field(
        description=(
            "What to look for: a question or keywords, e.g. 'when do late payments get "
            "escalated?'. Matches both exact terms and the same idea in other words."
        )
    )


async def _search_documents(ctx: ToolContext, data: SearchDocumentsInput) -> ToolOutput:
    hits = await document_service.search_chunks(ctx.session, ctx.organization_id, data.query)
    if not hits:
        return "No relevant passages found. Try other words, or the documents may not cover this."
    # search_result blocks let Claude cite the exact passages it used.
    return [
        {
            "type": "search_result",
            # How it was found travels in the source id, so the run page can show it.
            "source": f"doc://{hit.document_id}/chunk-{hit.chunk_index}?match={hit.match}&relevance={hit.relevance}",
            "title": hit.document_title + (f" (page {hit.page})" if hit.page else ""),
            "content": [{"type": "text", "text": hit.content}],
            "citations": {"enabled": True},
        }
        for hit in hits
    ]


SEARCH_DOCUMENTS = pydantic_tool(
    name="search_documents",
    description=(
        "Search the organization's documents (policies, contracts, handbooks...) by "
        "keywords and by meaning. Returns the most relevant passages, best first, which "
        "you can cite. Search again with other words if the results miss."
    ),
    input_model=SearchDocumentsInput,
    handler=_search_documents,
)
