from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


MAX_URL_LENGTH = 2048
LinkType = Literal["vaga", "livro", "tecnico", "outro"]
TriageStatus = Literal["para_ler", "lido"]
EnrichmentStatus = Literal[
    "not_queued", "pending", "processing", "completed", "failed_retryable", "failed_permanent"
]


class LinkCreate(BaseModel):
    url: str = Field(max_length=MAX_URL_LENGTH)


class LinkRead(BaseModel):
    id: UUID
    url: str
    domain: str
    status: str
    created_at: datetime
    link_type: LinkType
    updated_at: datetime
    title: str | None = None
    description: str | None = None
    suggested_type: LinkType | None = None
    ai_summary: str | None = None
    ai_model: str | None = None
    ai_error: str | None = None
    enriched_at: datetime | None = None
    enrichment_status: EnrichmentStatus = "not_queued"
    enrichment_attempts: int = 0
    enrichment_started_at: datetime | None = None
    enrichment_next_attempt_at: datetime | None = None
    enrichment_error: str | None = None


class ObsidianExportResult(BaseModel):
    exported: bool
    path: str
    reason: Literal["already_exists"] | None = None
