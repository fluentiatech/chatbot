"""Estrategia de chunking despachada por source_type (§3).

Regla de oro: un chunk debe responder una pregunta POR SÍ SOLO. Si depende del
chunk anterior, está mal troceado.

- Unidades atómicas (faq, jugador, normativa): 1 bloque = 1 chunk, overlap 0.
- Textos narrativos (historia, partido, noticia, default): semántico por
  párrafos hasta un tamaño objetivo, con overlap CONTEXTUAL (la última frase
  del chunk previo encabeza el siguiente para no perder el hilo).
"""
from __future__ import annotations

import re
from typing import Protocol

from ..config import tenant_name
from .normalize import estimate_tokens


class ChunkStrategy(Protocol):
    def split(self, text: str, meta: dict) -> list[str]: ...


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _last_sentence(text: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    return sentences[-1] if sentences else ""


class AtomicBlockStrategy:
    """Cada bloque separado por línea en blanco es un chunk independiente.

    Apto para FAQ (1 par P-R por bloque), fichas de jugador (1 jugador por
    bloque) y normativa (1 artículo/sección por bloque). Overlap cero.
    """

    def split(self, text: str, meta: dict) -> list[str]:
        blocks = _paragraphs(text)
        return blocks if blocks else [text.strip()]


class SemanticStrategy:
    """Acumula párrafos hasta `target_tokens`, con overlap contextual."""

    def __init__(self, target_tokens: int = 320, min_tokens: int = 120):
        self.target_tokens = target_tokens
        self.min_tokens = min_tokens

    def split(self, text: str, meta: dict) -> list[str]:
        paras = _paragraphs(text)
        if not paras:
            return [text.strip()]

        chunks: list[str] = []
        buf: list[str] = []
        buf_tokens = 0
        for para in paras:
            ptok = estimate_tokens(para)
            if buf and buf_tokens + ptok > self.target_tokens:
                chunks.append("\n\n".join(buf))
                # overlap contextual: arrancar el siguiente con la última frase
                carry = _last_sentence(buf[-1])
                buf = [carry] if carry else []
                buf_tokens = estimate_tokens(carry) if carry else 0
            buf.append(para)
            buf_tokens += ptok
        if buf:
            chunks.append("\n\n".join(buf))

        # Fusiona un último chunk demasiado pequeño con el anterior
        if len(chunks) >= 2 and estimate_tokens(chunks[-1]) < self.min_tokens:
            tail = chunks.pop()
            chunks[-1] = chunks[-1] + "\n\n" + tail
        return chunks


class Chunker:
    def __init__(self) -> None:
        self._strategies: dict[str, ChunkStrategy] = {}

    def register(self, source_type: str, strategy: ChunkStrategy) -> None:
        self._strategies[source_type] = strategy

    def split(self, source_type: str, text: str, meta: dict) -> list[str]:
        strategy = self._strategies.get(source_type) or self._strategies["__default__"]
        return strategy.split(text, meta)


# Registro de estrategias por source_type (§3)
chunker = Chunker()
_atomic = AtomicBlockStrategy()
_semantic = SemanticStrategy()
chunker.register("__default__", _semantic)
chunker.register("faq", _atomic)
chunker.register("jugador", _atomic)
chunker.register("plantilla", _atomic)
chunker.register("normativa", _atomic)
chunker.register("historia", _semantic)
chunker.register("partido", _semantic)
chunker.register("noticia", _semantic)
chunker.register("estadio", _semantic)
chunker.register("clasificacion", _atomic)


def build_embedding_text(chunk: str, *, tenant_id: str, source_type: str,
                         season: str | None, title: str | None) -> str:
    """Antepone una cabecera de contexto SOLO al texto que se vectoriza (§3).

    Mejora la recuperación: un chunk de crónica responde a "¿qué pasó contra el
    Mirandés?" aunque el cuerpo no repita 'Mirandés' en cada frase.
    Ejemplo: [Albacete Balompié · partido · 2025-26 · vs Mirandés J4]
    """
    parts = [tenant_name(tenant_id), source_type]
    if season:
        parts.append(season)
    if title:
        parts.append(title)
    header = "[" + " · ".join(parts) + "]"
    return f"{header}\n{chunk}"
