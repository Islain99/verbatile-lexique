"""Extensions PostgreSQL : recherche par trigrammes et sans accents.

Revision ID: 0001_extensions
Revises:
Create Date: 2026-12-19
"""
from alembic import op

revision = "0001_extensions"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # pg_trgm : recherche par motif, préfixe, suffixe (page « Dictionnaires »)
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    # unaccent : recherche « eleve » qui trouve « élève »
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS unaccent")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
