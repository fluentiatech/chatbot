"""Post-procesado del contexto antes de generar.

Dos trucos de la guía de retrieval, ambos sin coste y sin tocar la indexación:

- Deduplicación: descarta chunks casi idénticos (p. ej. el 3-2 al Real Madrid
  contado en el dataset de temporada y en el de historia) para no gastar
  presupuesto de contexto repitiendo. Umbral alto (Jaccard de palabras) para no
  descartar partidos realmente distintos, que comparten mucho vocabulario.

- "Lost in the middle": los LLM atienden mejor al principio y al final del
  contexto. Recolocamos los chunks más relevantes en los extremos y los menos
  relevantes en el centro.
"""
from __future__ import annotations

import re

from ..db.repository import RetrievedChunk

_WORD = re.compile(r"[a-záéíóúñ0-9]+", re.IGNORECASE)


def _wordset(text: str) -> frozenset[str]:
    return frozenset(w.lower() for w in _WORD.findall(text) if len(w) > 2)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / len(a | b)


def deduplicate(chunks: list[RetrievedChunk], threshold: float) -> list[RetrievedChunk]:
    """Quita near-duplicados conservando el de mayor rango (el primero que llega)."""
    kept: list[RetrievedChunk] = []
    seen: list[frozenset[str]] = []
    for c in chunks:
        ws = _wordset(c.content)
        if any(_jaccard(ws, s) >= threshold for s in seen):
            continue
        kept.append(c)
        seen.append(ws)
    return kept


def reorder_lost_in_the_middle(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    """Entrada ordenada por relevancia (mejor primero). Salida con los mejores en
    los extremos y los peores en el centro."""
    if len(chunks) <= 2:
        return chunks
    left: list[RetrievedChunk] = []
    right: list[RetrievedChunk] = []
    for i, c in enumerate(chunks):
        (left if i % 2 == 0 else right).append(c)
    return left + right[::-1]
