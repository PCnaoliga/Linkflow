from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, DateTime, Index, Integer, String, Text, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Link(Base):
    __tablename__ = "links"
    __table_args__ = (
        UniqueConstraint("url", name="uq_links_url"),
        CheckConstraint(
            "status IN ('inbox', 'para_ler', 'lendo', 'lido', 'arquivado', 'descartado')",
            name="ck_links_status",
        ),
        CheckConstraint(
            "link_type IN ('vaga', 'livro', 'tecnico', 'outro')",
            name="ck_links_link_type",
        ),
        CheckConstraint(
            "suggested_type IN ('vaga', 'livro', 'tecnico', 'outro')",
            name="ck_links_suggested_type",
        ),
        CheckConstraint(
            "enrichment_status IN ('not_queued', 'pending', 'processing', 'completed', "
            "'failed_retryable', 'failed_permanent')",
            name="ck_links_enrichment_status",
        ),
        CheckConstraint("enrichment_attempts >= 0", name="ck_links_enrichment_attempts"),
        Index("ix_links_enrichment_queue", "enrichment_status", "enrichment_next_attempt_at"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid, primary_key=True, server_default=text("gen_random_uuid()")
    )
    url: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), server_default="inbox")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    link_type: Mapped[str] = mapped_column(String(16), server_default="outro")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    suggested_type: Mapped[str | None] = mapped_column(String(16))
    ai_summary: Mapped[str | None] = mapped_column(Text)
    ai_model: Mapped[str | None] = mapped_column(String(100))
    ai_error: Mapped[str | None] = mapped_column(Text)
    enriched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enrichment_status: Mapped[str] = mapped_column(String(24), server_default="not_queued")
    enrichment_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    enrichment_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enrichment_next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enrichment_error: Mapped[str | None] = mapped_column(Text)
