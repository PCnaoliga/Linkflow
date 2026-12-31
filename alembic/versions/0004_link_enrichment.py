"""Adiciona metadados e fila de enriquecimento sem enfileirar o acervo antigo."""

import sqlalchemy as sa
from alembic import op


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = (
        sa.Column("title", sa.Text()),
        sa.Column("description", sa.Text()),
        sa.Column("suggested_type", sa.String(16)),
        sa.Column("ai_summary", sa.Text()),
        sa.Column("ai_model", sa.String(100)),
        sa.Column("ai_error", sa.Text()),
        sa.Column("enriched_at", sa.DateTime(timezone=True)),
        sa.Column("enrichment_status", sa.String(24), nullable=False, server_default="not_queued"),
        sa.Column("enrichment_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enrichment_started_at", sa.DateTime(timezone=True)),
        sa.Column("enrichment_next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("enrichment_error", sa.Text()),
    )
    for column in columns:
        op.add_column("links", column)
    op.create_check_constraint(
        "ck_links_suggested_type", "links", "suggested_type IN ('vaga', 'livro', 'tecnico', 'outro')"
    )
    op.create_check_constraint(
        "ck_links_enrichment_status", "links",
        "enrichment_status IN ('not_queued', 'pending', 'processing', 'completed', "
        "'failed_retryable', 'failed_permanent')",
    )
    op.create_check_constraint("ck_links_enrichment_attempts", "links", "enrichment_attempts >= 0")
    op.create_index(
        "ix_links_enrichment_queue", "links", ["enrichment_status", "enrichment_next_attempt_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_links_enrichment_queue", table_name="links")
    for name in ("ck_links_enrichment_attempts", "ck_links_enrichment_status", "ck_links_suggested_type"):
        op.drop_constraint(name, "links", type_="check")
    for name in (
        "enrichment_error", "enrichment_next_attempt_at", "enrichment_started_at",
        "enrichment_attempts", "enrichment_status", "enriched_at", "ai_error", "ai_model",
        "ai_summary", "suggested_type", "description", "title",
    ):
        op.drop_column("links", name)
