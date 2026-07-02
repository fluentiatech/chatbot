"""Carga un corpus mínimo de ejemplo del Albacete para probar el RAG end-to-end.

    python -m ia_del_alba.scripts.seed

Requiere DATABASE_URL y GEMINI_API_KEY configuradas (consume embeddings).
Es idempotente: reejecutar no duplica (idempotencia por content_hash, §4.2).
"""
from __future__ import annotations

import asyncio
from datetime import date

from ..config import settings
from ..db.pool import close_pool, open_pool
from ..ingestion.service import ingest_text

T = settings.default_tenant
S = settings.current_season

DOCS = [
    dict(
        source_type="historia",
        title="Fundación e historia del Albacete Balompié",
        raw_content=(
            "El Albacete Balompié es un club de fútbol fundado el 28 de julio de 1940 "
            "en Albacete, España. Disputa sus partidos como local en el estadio Carlos "
            "Belmonte.\n\n"
            "Su época dorada llegó en los años 90 de la mano del entrenador Benito Floro, "
            "cuando el equipo, apodado 'el Queso Mecánico', logró ascender a Primera "
            "División y mantenerse varias temporadas entre la élite del fútbol español."
        ),
    ),
    dict(
        source_type="estadio",
        title="Estadio Carlos Belmonte",
        raw_content=(
            "El Estadio Carlos Belmonte es el campo del Albacete Balompié. Está situado "
            "en la ciudad de Albacete y tiene un aforo aproximado de 17.300 espectadores.\n\n"
            "Para llegar al estadio se puede acceder en coche con aparcamiento en los "
            "alrededores, o mediante líneas de autobús urbano que conectan el centro de "
            "la ciudad con la zona del campo."
        ),
    ),
    dict(
        source_type="normativa",
        title="Campaña de abonos 2025-26",
        season=S,
        raw_content=(
            "Abono de temporada 2025-26 — Tribuna: el precio del abono de adulto en "
            "Tribuna es de 320 euros para la temporada completa.\n\n"
            "Abono de temporada 2025-26 — Fondo: el precio del abono de adulto en Fondo "
            "es de 180 euros. Existen descuentos para jóvenes, jubilados y carnet joven.\n\n"
            "Renovación: los abonados de la temporada anterior tienen un periodo de "
            "renovación preferente antes de la apertura de la venta libre."
        ),
    ),
    dict(
        source_type="faq",
        title="Preguntas frecuentes",
        raw_content=(
            "¿Dónde puedo ver los partidos del Albacete por televisión? Los partidos de "
            "LaLiga Hypermotion se emiten a través de LaLiga TV Hypermotion y la "
            "plataforma correspondiente de la operadora.\n\n"
            "¿Cómo contacto con el club? A través de la web oficial y las oficinas del "
            "club en el estadio Carlos Belmonte en horario de oficina."
        ),
    ),
    dict(
        source_type="partido",
        title="Jornada 4: Albacete vs Mirandés",
        season=S,
        event_date=date(2025, 9, 14),
        metadata=dict(competicion="LaLiga Hypermotion", jornada=4, rival="Mirandés",
                      resultado="1-2", local=True),
        raw_content=(
            "En la jornada 4 de LaLiga Hypermotion 2025-26, el Albacete Balompié cayó "
            "por 1-2 ante el Mirandés en el estadio Carlos Belmonte.\n\n"
            "El árbitro designado para el encuentro fue el colegiado del comité andaluz. "
            "El partido se pudo seguir por LaLiga TV Hypermotion en horario de tarde del "
            "domingo."
        ),
    ),
    dict(
        source_type="noticia",
        title="Fichaje de un nuevo delantero",
        season=S,
        event_date=date(2025, 8, 1),
        raw_content=(
            "El Albacete Balompié ha anunciado el fichaje de un nuevo delantero para la "
            "temporada 2025-26. El jugador llega procedente de un club de Segunda "
            "División y se incorpora a la disciplina del 'Queso Mecánico'.\n\n"
            "A lo largo de su carrera, el atacante ha pasado por las categorías "
            "inferiores de un club de Primera, debutó en Segunda con cesiones en clubes "
            "modestos y se consolidó como goleador en las últimas dos temporadas, lo que "
            "motivó el interés del Albacete."
        ),
    ),
]


async def main() -> None:
    await open_pool()
    try:
        for d in DOCS:
            res = await ingest_text(tenant_id=T, **d)
            print(f"  [{res.status:9}] {d['title']}  -> {res.chunks} chunks")
    finally:
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
