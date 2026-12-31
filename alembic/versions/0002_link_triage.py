"""Adiciona tipo e data da última atualização aos links."""

import sqlalchemy as sa
from alembic import op


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "links", sa.Column("link_type", sa.String(16), server_default="outro", nullable=False)
    )
    op.add_column(
        "links",
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_check_constraint(
        "ck_links_link_type",
        "links",
        "link_type IN ('vaga', 'livro', 'tecnico', 'artigo', 'entretenimento', 'outro')",
    )
    # Fotografia das regras da etapa 3: a migração não depende do classificador atual.
    op.execute(
        r"""
        WITH normalized AS (
            SELECT id, rtrim(lower(domain), '.') AS host,
                   substring(url FROM '^[^:]+://[^/?#]+(/[^?#]*)') AS path
            FROM links
        ), classified AS (
            SELECT id, CASE
                WHEN host ~ '(^|\.)(gupy\.io|greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com)$'
                  OR (host ~ '(^|\.)linkedin\.com$' AND path ~ '^/jobs(/|$)') THEN 'vaga'
                WHEN host ~ '(^|\.)(goodreads\.com|openlibrary\.org|books\.google\.com)$'
                  OR (host ~ '(^|\.)amazon\.com(\.br)?$' AND path ~ '^/(books|livros|kindle)(/|$)')
                  THEN 'livro'
                WHEN host ~ '(^|\.)(github\.com|gitlab\.com|dev\.to|stackoverflow\.com|python\.org|developer\.mozilla\.org|programmingfonts\.org)$'
                  THEN 'tecnico'
                WHEN host ~ '(^|\.)(medium\.com|substack\.com|wikipedia\.org|bbc\.com|reuters\.com)$'
                  THEN 'artigo'
                WHEN host ~ '(^|\.)(youtube\.com|youtu\.be|twitch\.tv|netflix\.com|spotify\.com)$'
                  THEN 'entretenimento'
                ELSE 'outro'
            END AS link_type
            FROM normalized
        )
        UPDATE links
        SET link_type = classified.link_type, updated_at = links.created_at
        FROM classified
        WHERE links.id = classified.id
        """
    )


def downgrade() -> None:
    op.drop_constraint("ck_links_link_type", "links", type_="check")
    op.drop_column("links", "updated_at")
    op.drop_column("links", "link_type")
