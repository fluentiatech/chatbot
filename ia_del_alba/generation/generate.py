"""Generación final con Gemini (§6).

Recibe contexto ya recuperado y se limita a redactar sobre él (principio §0.2).
Tope de salida acotado (§6.3) para no enrollarse: la salida es lo más caro.
"""
from __future__ import annotations

from dataclasses import dataclass

from google.genai import types

from ..config import settings
from ..db.repository import RetrievedChunk
from ..gemini_client import call_gemini, get_client
from .prompt import build_user_prompt, system_instructions


@dataclass
class Generation:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    citations: list[dict]


async def generate_answer(
    *,
    tenant_id: str,
    query: str,
    chunks: list[RetrievedChunk],
    history: list[dict],
    model: str,
    max_tokens: int | None = None,
) -> Generation:
    prompt, citations = build_user_prompt(query=query, chunks=chunks, history=history)
    base_tokens = max_tokens or settings.max_output_tokens
    if "flash" in model:
        # Flash: apagamos el "thinking" (solo redacta sobre el contexto). Todo el
        # presupuesto va a la respuesta.
        thinking = types.ThinkingConfig(thinking_budget=0)
        out_tokens = base_tokens
    else:
        # Pro NO permite thinking_budget=0: el razonamiento gasta tokens y, si el
        # tope es justo, corta la respuesta. Lo acotamos y reservamos sitio extra
        # (el thinking cuenta contra max_output_tokens).
        thinking = types.ThinkingConfig(thinking_budget=512)
        out_tokens = base_tokens + 1024
    resp = await call_gemini(lambda: get_client().aio.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instructions(tenant_id),
            temperature=0.2,
            max_output_tokens=out_tokens,
            thinking_config=thinking,
        ),
    ))
    usage = resp.usage_metadata
    return Generation(
        text=(resp.text or "").strip(),
        model=model,
        input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
        output_tokens=getattr(usage, "candidates_token_count", 0) or 0,
        citations=citations,
    )
