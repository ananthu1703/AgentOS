import asyncio
import os
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import asyncpg

from fastapi.testclient import TestClient

from app.agents.tools.research import SEARCH_DOCUMENTS
from app.db import create_engine, create_session_factory
from app.models.document import EMBEDDING_DIMENSIONS
from app.services.document_service import CHUNK_TARGET_CHARS, Page, backfill_embeddings, chunk_pages
from tests.conftest import _TEST_DSN
from tests.helpers import Account
from tests.tool_helpers import call_tool, make_pdf

DOCS_URL = "/api/v1/documents"

POLICY = (
    "# Travel Policy\n\nEmployees may book economy class for flights under 6 hours.\n\n"
    "Business class is allowed for flights over 6 hours with manager approval.\n\n"
    "Hotel stays are reimbursed up to $250 per night."
)


def upload(client: TestClient, account: Account, filename: str, data: bytes, title: str | None = None):
    form = {"title": title} if title else {}
    return client.post(DOCS_URL, files={"file": (filename, data)}, data=form, headers=account.headers)


def test_upload_text_document(client: TestClient, admin: Account) -> None:
    response = upload(client, admin, "travel.md", POLICY.encode(), title="Travel Policy")

    assert response.status_code == 201
    body = response.json()
    assert body["title"] == "Travel Policy"
    assert body["content_type"] == "text/markdown"
    assert body["chunk_count"] == 1
    assert [d["id"] for d in client.get(DOCS_URL, headers=admin.headers).json()] == [body["id"]]


def test_upload_pdf_keeps_page_numbers(client: TestClient, admin: Account) -> None:
    pdf = make_pdf(["Refunds are processed within ten days", "Invoices are payable in thirty days"])

    response = upload(client, admin, "terms.pdf", pdf)

    assert response.status_code == 201
    assert response.json()["chunk_count"] == 2
    [hit] = call_tool(SEARCH_DOCUMENTS, admin.org_id, admin.user_id, {"query": "invoices payable"})
    assert hit["title"] == "terms.pdf (page 2)"


def test_unsupported_and_empty_files_are_rejected(client: TestClient, admin: Account) -> None:
    assert upload(client, admin, "virus.exe", b"MZ...").status_code == 400
    assert upload(client, admin, "empty.txt", b"   \n").status_code == 400
    assert upload(client, admin, "latin1.txt", "caf\xe9".encode("latin-1")).status_code == 400
    assert upload(client, admin, "broken.pdf", b"not a pdf").status_code == 400


def test_upload_size_limit(client: TestClient, admin: Account) -> None:
    response = upload(client, admin, "big.txt", b"a" * (10 * 1024 * 1024 + 1))
    assert response.status_code == 413


def test_delete_requires_admin(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    bob = make_account("bob@other.example.com", "Bob's Org")
    client.post("/api/v1/members", json={"email": bob.email}, headers=admin.headers)
    doc_id = upload(client, admin, "travel.md", POLICY.encode()).json()["id"]

    assert client.delete(f"{DOCS_URL}/{doc_id}", headers=bob.headers_for(admin.org_id)).status_code == 403
    assert client.delete(f"{DOCS_URL}/{doc_id}", headers=admin.headers).status_code == 204
    assert client.get(DOCS_URL, headers=admin.headers).json() == []
    assert call_tool(SEARCH_DOCUMENTS, admin.org_id, admin.user_id, {"query": "hotel"}).startswith("No relevant passages")


def test_chunking_splits_long_text_on_paragraphs() -> None:
    paragraphs = [f"Paragraph {i}. " + "word " * 100 for i in range(10)]
    chunks = chunk_pages([Page(None, "\n\n".join(paragraphs))])

    assert len(chunks) > 1
    assert all(len(c.text) <= CHUNK_TARGET_CHARS for c in chunks)
    assert "".join(c.text for c in chunks).count("Paragraph") == 10  # nothing lost


# --- search_documents tool ---------------------------------------------------------


def test_search_returns_citable_search_results(client: TestClient, admin: Account) -> None:
    upload(client, admin, "travel.md", POLICY.encode(), title="Travel Policy")

    results = call_tool(SEARCH_DOCUMENTS, admin.org_id, admin.user_id, {"query": "hotel reimbursed"})

    [result] = results
    assert result["type"] == "search_result"
    assert result["title"] == "Travel Policy"
    assert result["citations"] == {"enabled": True}
    assert "$250 per night" in result["content"][0]["text"]


def test_search_falls_back_to_any_word(client: TestClient, admin: Account) -> None:
    upload(client, admin, "travel.md", POLICY.encode())
    # "spend" isn't in the document, so an all-words search finds nothing; the
    # any-word fallback does, and the reranker confirms it answers the question.
    results = call_tool(SEARCH_DOCUMENTS, admin.org_id, admin.user_id, {"query": "How much can I spend on a hotel?"})
    assert len(results) == 1
    # A single shared word isn't enough when the passage doesn't answer the query.
    nonsense = call_tool(SEARCH_DOCUMENTS, admin.org_id, admin.user_id, {"query": "submarine hotel"})
    assert nonsense.startswith("No relevant passages")


def test_search_is_isolated_between_organizations(
    client: TestClient, admin: Account, make_account: Callable[..., Account]
) -> None:
    other = make_account("other@globex.example.com", "Globex")
    upload(client, admin, "travel.md", POLICY.encode())

    result = call_tool(SEARCH_DOCUMENTS, other.org_id, other.user_id, {"query": "hotel"})

    assert result.startswith("No relevant passages")


# --- Hybrid retrieval (keyword + semantic + reranking) -----------------------------


def search(client: TestClient, account: Account, query: str) -> list[dict[str, Any]]:
    result = call_tool(SEARCH_DOCUMENTS, account.org_id, account.user_id, {"query": query})
    return [] if isinstance(result, str) else result


def found_by(hit: dict[str, Any]) -> str:
    return parse_qs(urlparse(hit["source"]).query)["match"][0]


def test_uploads_store_embeddings(client: TestClient, admin: Account) -> None:
    client.post("/api/v1/demo/seed", headers=admin.headers)

    async def stored() -> list[int]:
        conn = await asyncpg.connect(_TEST_DSN)
        try:
            rows = await conn.fetch("SELECT vector_dims(embedding) AS dims FROM document_chunks")
        finally:
            await conn.close()
        return [row["dims"] for row in rows]

    dims = asyncio.run(stored())
    assert dims and set(dims) == {EMBEDDING_DIMENSIONS}


def test_paraphrased_question_finds_the_right_policy(client: TestClient, admin: Account) -> None:
    """No shared keywords with the answer: semantic search finds it, the reranker puts it first."""
    client.post("/api/v1/demo/seed", headers=admin.headers)

    [best, *_] = search(client, admin, "Can a customer get their money back if we billed them twice?")

    assert best["title"] == "Refund Policy"
    assert "Duplicate charges are always refunded" in best["content"][0]["text"]


def test_exact_terms_still_match_by_keyword(client: TestClient, admin: Account) -> None:
    client.post("/api/v1/demo/seed", headers=admin.headers)

    [best, *_] = search(client, admin, "net 45 terms Finance Director")

    assert best["title"] == "Accounts Receivable and Collections Policy"
    assert found_by(best) in {"keyword", "both"}


def test_unrelated_query_returns_nothing_rather_than_noise(client: TestClient, admin: Account) -> None:
    """Vector search always has a nearest neighbour; irrelevant ones are dropped."""
    client.post("/api/v1/demo/seed", headers=admin.headers)
    assert search(client, admin, "INV-1002") == []


def test_backfill_embeds_older_passages(client: TestClient, admin: Account) -> None:
    client.post("/api/v1/demo/seed", headers=admin.headers)

    async def clear_then_backfill() -> tuple[int, int]:
        conn = await asyncpg.connect(_TEST_DSN)
        try:
            await conn.execute("UPDATE document_chunks SET embedding = NULL")
            engine = create_engine(os.environ["DATABASE_URL"])
            done = await backfill_embeddings(create_session_factory(engine))
            await engine.dispose()
            missing = await conn.fetchval("SELECT count(*) FROM document_chunks WHERE embedding IS NULL")
        finally:
            await conn.close()
        return done, missing

    done, missing = asyncio.run(clear_then_backfill())
    assert done > 0 and missing == 0
