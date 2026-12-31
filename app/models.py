from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, String, Text, UniqueConstraint, Uuid, func, text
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
