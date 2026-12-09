"""Local text models for document search: embeddings and a reranker.

Both run on the CPU through fastembed (ONNX), so search needs no API key and
works the same with every LLM provider. The models are downloaded once into
MODEL_CACHE_DIR and loaded on first use. Model calls are CPU-bound, so they
run in a worker thread to keep the event loop free.
"""

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from asyncer import asyncify

from app.config import get_settings

if TYPE_CHECKING:
    from fastembed import TextEmbedding
    from fastembed.rerank.cross_encoder import TextCrossEncoder


@lru_cache
def _embedder() -> "TextEmbedding":
    from fastembed import TextEmbedding  # imported lazily: loading onnxruntime takes a moment

    settings = get_settings()
    return TextEmbedding(settings.embedding_model, cache_dir=str(Path(settings.model_cache_dir).expanduser()))


@lru_cache
def _reranker() -> "TextCrossEncoder":
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    settings = get_settings()
    return TextCrossEncoder(settings.rerank_model, cache_dir=str(Path(settings.model_cache_dir).expanduser()))


def passage_text(title: str, content: str) -> str:
    """What gets embedded and reranked: the title gives a passage its context."""
    return f"{title}\n{content}"


async def embed_passages(texts: list[str]) -> list[list[float]]:
    def run() -> list[list[float]]:
        return [vector.tolist() for vector in _embedder().passage_embed(texts)]

    return await asyncify(run)() if texts else []


async def embed_query(text: str) -> list[float]:
    def run() -> list[float]:
        return next(iter(_embedder().query_embed([text]))).tolist()

    return await asyncify(run)()


async def rerank(query: str, texts: list[str]) -> list[float]:
    """Relevance of each text to the query (higher is better; a cross-encoder reads both together)."""

    def run() -> list[float]:
        return [float(score) for score in _reranker().rerank(query, texts)]

    return await asyncify(run)() if texts else []
