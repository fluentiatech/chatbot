"""Routing de modelos (§6.1): la mayor palanca de coste.

El 80-90% de las consultas de un bot de aficionado son lookups → Flash.
Pro solo para síntesis/narrativa (comparar, resumir, narrar una carrera).
"""
from __future__ import annotations

from ..config import settings
from ..retrieval.planner import RetrievalPlan


def select_model(plan: RetrievalPlan) -> str:
    # Pro solo si hay verdadera síntesis Y el interruptor de calidad está activo.
    # Por defecto, Flash (el grueso de las consultas y mucho más barato).
    if plan.needs_synthesis and settings.enable_quality_model:
        return settings.gen_model_quality   # gemini-2.5-pro
    return settings.gen_model_fast          # gemini-2.5-flash
