"""Taxonomía cerrada y versionada (§2.3). Vive en código, no como strings sueltos.

Gobierna el chunking (§3) y el filtrado de retrieval (§5).
"""
from __future__ import annotations

from enum import Enum


class SourceType(str, Enum):
    historia = "historia"          # evergreen / static
    estadio = "estadio"            # evergreen / static
    normativa = "normativa"        # evergreen / static (reglamento abonos, tienda)
    faq = "faq"                    # evergreen / static
    jugador = "jugador"            # por temporada / seasonal
    plantilla = "plantilla"        # por temporada / seasonal
    clasificacion = "clasificacion"  # volátil
    partido = "partido"            # volátil (acumulativo)
    noticia = "noticia"            # volátil (archivable)


class RelevanceDecay(str, Enum):
    static = "static"
    seasonal = "seasonal"
    volatile = "volatile"


# Decaimiento por tipo (base para la gestión de caducidad sin reindexar, §2.2)
DECAY_BY_TYPE: dict[SourceType, RelevanceDecay] = {
    SourceType.historia: RelevanceDecay.static,
    SourceType.estadio: RelevanceDecay.static,
    SourceType.normativa: RelevanceDecay.static,
    SourceType.faq: RelevanceDecay.static,
    SourceType.jugador: RelevanceDecay.seasonal,
    SourceType.plantilla: RelevanceDecay.seasonal,
    SourceType.clasificacion: RelevanceDecay.volatile,
    SourceType.partido: RelevanceDecay.volatile,
    SourceType.noticia: RelevanceDecay.volatile,
}
