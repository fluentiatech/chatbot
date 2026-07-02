"""Contrato de metadatos por source_type (§2.4).

El JSONB guarda lo específico sin migrar la tabla. Lo que se filtra/muestra
de forma estructurada va a columnas (season, event_date); lo descriptivo, aquí.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class _Base(BaseModel):
    model_config = ConfigDict(extra="allow")  # tolera campos extra; no migrar por cada add


class JugadorMeta(_Base):
    nombre: str | None = None      # opcional: el nombre va en el título del documento
    dorsal: int | None = None
    posicion: str | None = None
    nacionalidad: str | None = None


class PartidoMeta(_Base):
    competicion: str | None = None   # opcionales: en ingesta a granel el detalle
    jornada: int | None = None       # va en el título/cuerpo del documento
    rival: str | None = None
    resultado: str | None = None     # '3-2'
    local: bool | None = None


class NormativaMeta(_Base):
    seccion: str | None = None


class NoticiaMeta(_Base):
    titular: str | None = None


# Mapa source_type → schema. Si no hay schema, se acepta dict libre validado como _Base.
METADATA_SCHEMAS: dict[str, type[_Base]] = {
    "jugador": JugadorMeta,
    "partido": PartidoMeta,
    "normativa": NormativaMeta,
    "noticia": NoticiaMeta,
}


def validate_metadata(source_type: str, metadata: dict) -> dict:
    """Valida metadata contra el schema del source_type y devuelve dict normalizado."""
    schema = METADATA_SCHEMAS.get(source_type, _Base)
    return schema.model_validate(metadata or {}).model_dump(exclude_none=True)
