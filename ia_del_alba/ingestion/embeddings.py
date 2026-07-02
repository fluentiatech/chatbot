"""Embeddings con Gemini (gemini-embedding-001).

El modelo y la versión viajan con cada chunk (§2.2, §4.3): cambiar de modelo
es una migración versionada (§7), nunca un "reindexar a ciegas".

gemini-embedding-001 con output_dimensionality != 3072 NO viene normalizado,
así que normalizamos L2 nosotros (el índice HNSW usa cosine, §2.2).
"""
from __future__ import annotations

import asyncio
import math

from google.genai import types

from ..config import settings
from ..gemini_client import call_gemini, get_client


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm == 0:
        return vec
    return [x / norm for x in vec]


class Embedder:
    model = settings.embedding_model          # 'gemini-embedding-001'
    version = settings.embedding_version       # incrementa al migrar
    dim = settings.embedding_dim               # 1536

    async def _embed_one(self, text: str, task_type: str) -> list[float]:
        # call_gemini aporta semáforo global de concurrencia + reintentos.
        resp = await call_gemini(lambda: get_client().aio.models.embed_content(
            model=self.model,
            contents=[text],
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self.dim,
            ),
        ))
        return _l2_normalize(list(resp.embeddings[0].values))

    async def _embed(self, texts: list[str], task_type: str) -> list[list[float]]:
        # gather preserva el orden de entrada → cada chunk conserva su vector.
        # La concurrencia real la limita el semáforo global de call_gemini.
        return await asyncio.gather(*(self._embed_one(t, task_type) for t in texts))

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Para ingesta: vectoriza el corpus."""
        return await self._embed(texts, task_type="RETRIEVAL_DOCUMENT")

    async def embed_query(self, text: str) -> list[float]:
        """Para retrieval: vectoriza la pregunta del usuario."""
        return (await self._embed([text], task_type="RETRIEVAL_QUERY"))[0]


embedder = Embedder()
