"""Consolida as categorias do MVP sem alterar o histórico de triagem."""

from alembic import op


revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Reclassifica somente o tipo. Nenhuma URL, status ou data de triagem é alterada.
    op.execute(
        r"""
        WITH normalized AS (
            SELECT id, rtrim(lower(domain), '.') AS host,
                   lower(substring(url FROM '^[^:]+://[^/?#]+(/[^?#]*)')) AS path
            FROM links
        ), classified AS (
            SELECT id, CASE
                WHEN host ~ '(^|\.)(gupy\.io|greenhouse\.io|lever\.co|jobs\.ashbyhq\.com|workable\.com|solides\.com\.br|inhire\.app|catho\.com\.br)$'
                  OR host ~ '(^|\.)glassdoor\.(com(\.br|\.au|\.mx)?|co\.(uk|in)|ca|de|fr|es|it|ie|nl|sg)$'
                  OR (host ~ '(^|\.)linkedin\.com$' AND path ~ '^/jobs(/|$)')
                  OR path ~ '^/(careers|carreiras|trabalhe-conosco)(/|$)'
                  THEN 'vaga'
                WHEN host ~ '\.(edu(\.br)?|study)$'
                  OR host ~ '^(docs|developer)\.'
                  OR host ~ '(^|\.)(github\.com|gitlab\.com|dev\.to|stackoverflow\.com|python\.org|programmingfonts\.org|arxiv\.org|roadmap\.sh|coursera\.org|udemy\.com|edx\.org|khanacademy\.org|freecodecamp\.org|scholar\.google\.com)$'
                  THEN 'tecnico'
                WHEN host ~ '(^|\.)(goodreads\.com|skoob\.com\.br|openlibrary\.org|books\.google\.com)$'
                  OR host ~ '(^|\.)amazon\.(com(\.br|\.be|\.au|\.mx|\.tr)?|co\.(uk|jp|za)|ca|fr|de|es|it|nl|se|pl|in|sg|ae|sa|eg|cn|ie)$'
                  THEN CASE WHEN path ~ '(^|/)(computers|computing|computer-science|computers-technology|programming|programacao|programação|programa%c3%a7%c3%a3o|engenharia|engineering|technology|tecnologia)(/|$)'
                            THEN 'tecnico' ELSE 'livro' END
                ELSE 'outro'
            END AS link_type
            FROM normalized
        )
        UPDATE links
        SET link_type = classified.link_type
        FROM classified
        WHERE links.id = classified.id AND links.link_type <> classified.link_type
        """
    )
    op.drop_constraint("ck_links_link_type", "links", type_="check")
    op.create_check_constraint(
        "ck_links_link_type", "links", "link_type IN ('vaga', 'livro', 'tecnico', 'outro')"
    )


def downgrade() -> None:
    # Volta a aceitar os tipos antigos, sem apagar ou reclassificar triagens.
    op.drop_constraint("ck_links_link_type", "links", type_="check")
    op.create_check_constraint(
        "ck_links_link_type",
        "links",
        "link_type IN ('vaga', 'livro', 'tecnico', 'artigo', 'entretenimento', 'outro')",
    )
