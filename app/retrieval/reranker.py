"""Document reranking over fused retrieval results."""

from __future__ import annotations

import logging

from app.providers.base import RerankProvider
from app.schemas.retrieval import RetrievedChunk

logger = logging.getLogger(__name__)


class DocumentReranker:
    def __init__(self, provider: RerankProvider) -> None:
        self._provider = provider

    async def rerank(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        *,
        top_n: int,
    ) -> list[RetrievedChunk]:
        if not chunks:
            return []
        documents = [chunk.content for chunk in chunks]
        ranked = await self._provider.rerank(query, documents, top_n=min(top_n, len(chunks)))
        results: list[RetrievedChunk] = []
        for new_rank, (original_index, score) in enumerate(ranked, start=1):
            chunk = chunks[original_index].model_copy(deep=True)
            chunk.score = score
            chunk.rank = new_rank
            chunk.source = "rerank"
            results.append(chunk)
        logger.info(
            "rerank_completed",
            extra={
                "candidates": len(chunks),
                "top_n": len(results),
                "top_score": round(float(results[0].score), 4) if results else 0.0,
                "input_items": [
                    {
                        "chunk_id": chunk.chunk_id,
                        "document_id": chunk.document_id,
                        "section": chunk.section or "",
                        "score": round(float(chunk.score), 4),
                        "excerpt": chunk.content[:100],
                    }
                    for chunk in chunks[:10]
                ],
                "output_items": [
                    {
                        "chunk_id": chunk.chunk_id,
                        "document_id": chunk.document_id,
                        "section": chunk.section or "",
                        "score": round(float(chunk.score), 4),
                        "rank": chunk.rank,
                        "excerpt": chunk.content[:100],
                    }
                    for chunk in results
                ],
            },
        )
        return results
