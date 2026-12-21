"""Index plein texte des définitions anglaises (phase 6).

Revision ID: 0004_search_index_en
Revises: 0003_search_indexes
"""
from alembic import op

revision = "0004_search_index_en"
down_revision = "0003_search_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS ix_senses_definition_fts_en "
               "ON senses USING gin (to_tsvector('english', definition))")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_senses_definition_fts_en")
