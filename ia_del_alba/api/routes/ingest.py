"""POST /ingest — interfaz manual de ingesta (§4.1).

Mismo punto de entrada que usarán los pipelines automáticos en la fase siguiente.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...domain.enums import SourceType
from ...ingestion.service import ingest_text
from ..deps import get_tenant_id

router = APIRouter(tags=["ingest"])


class IngestRequest(BaseModel):
    source_type: SourceType
    raw_content: str = Field(min_length=1)
    title: str | None = None
    source_url: str | None = None
    season: str | None = None
    event_date: date | None = None
    metadata: dict = Field(default_factory=dict)


class IngestResponse(BaseModel):
    status: str
    document_id: str
    chunks: int


@router.post("/ingest", response_model=IngestResponse)
async def ingest(req: IngestRequest, tenant_id: str = Depends(get_tenant_id)) -> IngestResponse:
    result = await ingest_text(
        tenant_id=tenant_id,
        source_type=req.source_type.value,
        raw_content=req.raw_content,
        title=req.title,
        source_url=req.source_url,
        season=req.season,
        event_date=req.event_date,
        metadata=req.metadata,
    )
    return IngestResponse(status=result.status, document_id=result.document_id, chunks=result.chunks)
