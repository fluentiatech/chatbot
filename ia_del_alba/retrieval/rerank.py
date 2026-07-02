"""Selección final de contexto (§5.3) y umbral de "no sé" (§5.4).

Reranking LOCAL, sin llamada a ningún modelo: reordena los candidatos del
híbrido combinando su posición RRF (ya ordenada) con la similitud coseno que la
búsqueda vectorial devuelve por chunk. Antes esto era una llamada generativa
extra por consulta (la de peor ROI del pipeline); ahora es coste cero y
determinista. Si en el futuro hace falta más calidad, aquí se enchufa un
cross-encoder (`bge-reranker-v2-m3`) o Cohere/Voyage rerank tras los candidatos.
"""
from __future__ import annotations

from ..config import settings
from ..db.repository import RetrievedChunk


def rerank(candidates: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """Devuelve los top-N candidatos EN ORDEN RRF.

    Los candidatos ya llegan ordenados por RRF (fusión de denso + léxico), que es
    mejor ranking que el coseno a secas: reordenar por similitud coseno enterraría
    aciertos léxicos (p. ej. un nombre propio o una jornada concreta) bajo chunks
    semánticamente parecidos pero irrelevantes. Por eso solo recortamos a top-N.
    """
    return candidates[: settings.rerank_top_n]


def passes_threshold(candidates: list[RetrievedChunk]) -> bool:
    """True si hay confianza suficiente para responder (§5.4)."""
    if not candidates:
        return False
    best = max(c.similarity for c in candidates)
    return best >= settings.similarity_threshold
