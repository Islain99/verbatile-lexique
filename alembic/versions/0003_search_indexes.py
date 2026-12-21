"""Index de recherche dans les définitions (plein texte) pour /v1/{langue}/search?mode=definition.

Revision ID: 0003_search_indexes
Revises: 0002_schema
"""
from alembic import op

revision = "0003_search_indexes"
down_revision = "0002_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Une expression par configuration de langue : la requête doit reprendre
    # exactement la même expression pour que PostgreSQL utilise l'index.
    op.execute("CREATE INDEX IF NOT EXISTS ix_senses_definition_fts_fr "
               "ON senses USING gin (to_tsvector('french', definition))")
    # L'index anglais est ajouté par 0004_search_index_en.


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_senses_definition_fts_fr")
