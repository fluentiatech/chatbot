"""Carga masiva de ficheros de texto del corpus.

Recorre ia_del_alba/corpus/<source_type>/*.txt (y *.md) y los ingesta. El
nombre de la subcarpeta determina el source_type; el nombre del fichero, el
título por defecto. Soporta frontmatter opcional entre '---' para season,
event_date, source_url y metadatos (claves 'meta.*').

    python -m ia_del_alba.scripts.ingest_files
    python -m ia_del_alba.scripts.ingest_files --path otra/carpeta

Idempotente: reejecutar no duplica (§4.2).
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import date
from pathlib import Path

from ..db.pool import close_pool, open_pool
from ..domain.enums import SourceType
from ..ingestion.service import ingest_text

CORPUS_DIR = Path(__file__).resolve().parent.parent / "corpus"
VALID_TYPES = {t.value for t in SourceType}
SUBDIRS = list(VALID_TYPES)


def _ensure_dirs() -> None:
    for st in SUBDIRS:
        (CORPUS_DIR / st).mkdir(parents=True, exist_ok=True)


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """Extrae un bloque '---' inicial. Devuelve (campos, cuerpo)."""
    if not text.lstrip().startswith("---"):
        return {}, text
    stripped = text.lstrip()
    end = stripped.find("\n---", 3)
    if end == -1:
        return {}, text
    header = stripped[3:end].strip()
    body = stripped[end + 4 :].lstrip("\n")
    fields: dict = {}
    for line in header.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, val = line.partition(":")
        fields[key.strip()] = val.strip()
    return fields, body


def _coerce(val: str):
    low = val.lower()
    if low in {"true", "false"}:
        return low == "true"
    if val.isdigit():
        return int(val)
    return val


def _build_args(source_type: str, path: Path, raw: str) -> dict:
    fields, body = _parse_frontmatter(raw)
    metadata = {
        k[len("meta.") :]: _coerce(v)
        for k, v in fields.items()
        if k.startswith("meta.")
    }
    event_date = None
    if fields.get("event_date"):
        try:
            event_date = date.fromisoformat(fields["event_date"])
        except ValueError:
            pass
    return dict(
        source_type=source_type,
        raw_content=body,
        title=fields.get("title") or path.stem.replace("_", " "),
        source_url=fields.get("source_url"),
        season=fields.get("season"),
        event_date=event_date,
        metadata=metadata,
    )


async def main(root: Path) -> None:
    _ensure_dirs()
    files = [
        p for p in root.rglob("*")
        if p.suffix.lower() in {".txt", ".md"}
        and p.name.lower() != "readme.md"
        and p.parent.name in VALID_TYPES
    ]
    if not files:
        print(f"No hay ficheros .txt/.md en subcarpetas de tipo válido bajo {root}")
        print(f"Tipos válidos: {', '.join(sorted(VALID_TYPES))}")
        return

    from ..config import settings
    await open_pool()
    total_chunks = 0
    try:
        for path in sorted(files):
            source_type = path.parent.name
            raw = path.read_text(encoding="utf-8")
            args = _build_args(source_type, path, raw)
            res = await ingest_text(tenant_id=settings.default_tenant, **args)
            total_chunks += res.chunks
            rel = path.relative_to(root)
            print(f"  [{res.status:9}] {rel}  -> {res.chunks} chunks")
    finally:
        await close_pool()
    print(f"\nHecho. {len(files)} ficheros procesados, {total_chunks} chunks nuevos.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--path", default=str(CORPUS_DIR), help="carpeta raíz del corpus")
    args = ap.parse_args()
    asyncio.run(main(Path(args.path)))
