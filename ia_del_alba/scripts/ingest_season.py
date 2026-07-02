"""Ingesta del dataset estructurado de una temporada (partido a partido).

Trocea un .md con la estructura de 'albacete_balompie_2025-26_dataset.md':
cada sección '## ' / '# ' se convierte en un documento independiente.

  - '## Jornada N — Local X-Y Visitante (Albacete local|visitante)'  -> partido (liga)
  - '## Copa del Rey, <ronda> — ... X-Y ...'                          -> partido (copa)
  - secciones con 'Clasificación'                                     -> clasificacion
  - resto (resumen, conclusiones, estadísticas, goleador...)          -> noticia
  - notas para el ingeniero (Recomendaciones, Caveats, Fuentes)       -> descartadas

Cada partido lleva metadatos (jornada, rival, resultado, local, competición) y
event_date. Idempotente (§4.2): reejecutar no duplica.

    python -m ia_del_alba.scripts.ingest_season --file "C:/ruta/al/dataset.md"
"""
from __future__ import annotations

import argparse
import asyncio
import re
from datetime import date
from pathlib import Path

from ..config import settings
from ..db.pool import close_pool, open_pool
from ..ingestion.service import ingest_text

DEFAULT_FILE = r"c:/Users/dmp20/Downloads/albacete_balompie_2025-26_dataset.md"
SEASON = "2025-26"

# Secciones que NO son contenido para el aficionado (notas de datos).
SKIP_HEADINGS = {
    "Recomendaciones",
    "Advertencias y limitaciones de los datos (Caveats)",
    "Fuentes consultadas",
}

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "octubre": 10, "noviembre": 11,
    "diciembre": 12,
}

_DATE_RE = re.compile(r"(\d{1,2}) de ([a-záéíóú]+) de (\d{4})", re.IGNORECASE)
_LIGA_RE = re.compile(
    r"^Jornada\s+(\d+)\s*$"  # left part
)
_SCORE_RE = re.compile(r"^(.*?)\s+(\d+)-(\d+)\s+(.*)$")


def parse_event_date(body: str) -> date | None:
    m = _DATE_RE.search(body)
    if not m:
        return None
    day, month_name, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
    month = MESES.get(month_name)
    if not month:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _clean_team(name: str) -> str:
    # corta paréntesis finales ("Celta de Vigo (Albacete gana 3-0...)")
    return re.sub(r"\s*\(.*$", "", name).strip()


def classify(heading: str, body: str) -> tuple[str, dict]:
    """Devuelve (source_type, metadata)."""
    # ── Partido de liga ──────────────────────────────────────────
    if heading.startswith("Jornada ") and " — " in heading:
        left, right = heading.split(" — ", 1)
        jm = re.match(r"Jornada\s+(\d+)", left)
        sm = _SCORE_RE.match(right)
        if jm and sm:
            team_a, ga, gb, rest = sm.group(1), sm.group(2), sm.group(3), sm.group(4)
            team_b = _clean_team(rest)
            local = "Albacete local" in heading or "(Albacete local" in right
            albacete_is_a = "Albacete" in team_a
            rival = _clean_team(team_b if albacete_is_a else team_a)
            return "partido", {
                "competicion": "LaLiga Hypermotion",
                "jornada": int(jm.group(1)),
                "rival": rival,
                "resultado": f"{ga}-{gb}",
                "local": local,
            }

    # ── Partido de Copa del Rey ─────────────────────────────────
    if heading.startswith("Copa del Rey,") and " — " in heading:
        left, right = heading.split(" — ", 1)
        ronda = left.replace("Copa del Rey,", "").strip()
        sm = _SCORE_RE.match(right)
        if sm:
            team_a, ga, gb, rest = sm.group(1), sm.group(2), sm.group(3), sm.group(4)
            team_a, team_b = _clean_team(team_a), _clean_team(rest)
            albacete_is_a = "Albacete" in team_a
            rival = team_b if albacete_is_a else team_a
            return "partido", {
                "competicion": "Copa del Rey",
                "ronda": ronda,
                "rival": rival,
                "resultado": f"{ga}-{gb}",
                "local": albacete_is_a,
            }

    # ── Clasificación ───────────────────────────────────────────
    if "Clasificación" in heading or "Clasificacion" in heading:
        return "clasificacion", {}

    # ── Resto: actualidad / estadísticas ────────────────────────
    return "noticia", {}


def split_sections(text: str) -> list[tuple[str, str]]:
    """Parte el documento en (heading, body) por encabezados '# ' y '## '."""
    lines = text.splitlines()
    sections: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in lines:
        m = re.match(r"^#{1,2}\s+(.*)$", line)
        if m:
            if current:
                sections.append(current)
            current = (m.group(1).strip(), [])
        elif current:
            current[1].append(line)
    if current:
        sections.append(current)
    return [(h, "\n".join(b).strip()) for h, b in sections]


async def main(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    sections = split_sections(text)

    await open_pool()
    counts: dict[str, int] = {}
    total_chunks = 0
    skipped = 0
    try:
        for heading, body in sections:
            if heading in SKIP_HEADINGS:
                skipped += 1
                continue
            if len(body) < 40:          # encabezados-contenedor sin cuerpo útil
                skipped += 1
                continue
            source_type, metadata = classify(heading, body)
            content = f"{heading}\n\n{body}"
            res = await ingest_text(
                tenant_id=settings.default_tenant,
                source_type=source_type,
                raw_content=content,
                title=heading,
                season=SEASON,
                event_date=parse_event_date(body),
                metadata=metadata,
            )
            counts[source_type] = counts.get(source_type, 0) + 1
            total_chunks += res.chunks
            print(f"  [{res.status:9}] ({source_type:13}) {heading[:60]} -> {res.chunks} ch")
    finally:
        await close_pool()

    print(f"\nResumen: {sum(counts.values())} documentos, {total_chunks} chunks, {skipped} secciones descartadas.")
    for st, n in sorted(counts.items()):
        print(f"  - {st}: {n}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=DEFAULT_FILE)
    args = ap.parse_args()
    asyncio.run(main(Path(args.file)))
