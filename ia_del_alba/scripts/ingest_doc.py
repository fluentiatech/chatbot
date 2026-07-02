"""Ingesta de un documento evergreen estructurado (historia, leyendas, etc.).

Trocea un .md por encabezados (niveles #, ##, ###) y crea un documento por
sección — así cada leyenda, entrenador o hito es recuperable por separado.

A diferencia de ingest_season.py (partidos, volátil), aquí el contenido es
evergreen: source_type 'historia' por defecto (season=NULL), salvo las secciones
de estadio/instalaciones, que van a 'estadio'. Las secciones meta (Caveats,
Fuentes) se descartan.

    python -m ia_del_alba.scripts.ingest_doc --file "C:/ruta/historia.md"
    python -m ia_del_alba.scripts.ingest_doc --file "..." --source-type historia
"""
from __future__ import annotations

import argparse
import asyncio
import re
from pathlib import Path

from ..config import settings
from ..db.pool import close_pool, open_pool
from ..ingestion.service import ingest_text

SKIP_HEADINGS = {
    "Advertencias y limitaciones de los datos (Caveats)",
    "Fuentes consultadas",
}
# Palabras clave de encabezado por tipo de contenido.
ESTADIO_KW = ("estadio", "ciudad deportiva", "instalaciones")
CLASIF_KW = ("clasificación", "clasificacion", "evolución", "evolucion",
             "resultados de liga", "tabla de la liga")
JUGADOR_KW = ("porteros", "defensas", "centrocampistas", "delanteros",
              "goleadores", "estadísticas de los jugadores", "estadisticas de los jugadores",
              "plantilla", "minutos por jugador")
# Marcador de partido (1-3, 0-0…); evita "2022-23" exigiendo 1-2 dígitos por lado.
_SCORE = re.compile(r"\b\d{1,2}\s*-\s*\d{1,2}\b")


def split_sections(text: str) -> list[tuple[str, str]]:
    """Parte por encabezados de nivel 1 a 3 -> (heading, body)."""
    sections: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in text.splitlines():
        m = re.match(r"^#{1,3}\s+(.*)$", line)
        if m:
            if current:
                sections.append(current)
            current = (m.group(1).strip(), [])
        elif current:
            current[1].append(line)
    if current:
        sections.append(current)
    return [(h, "\n".join(b).strip()) for h, b in sections]


def classify(heading: str, default: str) -> str:
    """Clasifica una sección por su encabezado. Permite mezclar tipos en un mismo
    documento (clasificación, partidos, jugadores, estadio) y deja el resto en el
    tipo por defecto."""
    h = heading.lower()
    if any(kw in h for kw in ESTADIO_KW):
        return "estadio"
    # Cabecera de partido: lleva "—" y un marcador (Semifinal — Albacete 1-3 Levante).
    if "—" in heading and _SCORE.search(heading):
        return "partido"
    if any(kw in h for kw in CLASIF_KW):
        return "clasificacion"
    if any(kw in h for kw in JUGADOR_KW):
        return "jugador"
    return default


async def main(path: Path, default_type: str, season: str | None) -> None:
    text = path.read_text(encoding="utf-8")
    sections = split_sections(text)

    await open_pool()
    counts: dict[str, int] = {}
    total_chunks = skipped = 0
    try:
        for heading, body in sections:
            if heading in SKIP_HEADINGS or len(body) < 40:
                skipped += 1
                continue
            source_type = classify(heading, default_type)
            res = await ingest_text(
                tenant_id=settings.default_tenant,
                source_type=source_type,
                raw_content=f"{heading}\n\n{body}",
                title=heading,
                season=season,
                metadata={},
            )
            counts[source_type] = counts.get(source_type, 0) + 1
            total_chunks += res.chunks
            print(f"  [{res.status:9}] ({source_type:8}) {heading[:58]} -> {res.chunks} ch")
    finally:
        await close_pool()

    print(f"\nResumen: {sum(counts.values())} documentos, {total_chunks} chunks, {skipped} descartadas.")
    for st, n in sorted(counts.items()):
        print(f"  - {st}: {n}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--source-type", default="historia")
    ap.add_argument("--season", default=None)
    args = ap.parse_args()
    asyncio.run(main(Path(args.file), args.source_type, args.season))
