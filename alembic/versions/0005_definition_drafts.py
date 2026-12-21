"""Brouillons de fiches rédigés par IA pour les formes orphelines (phase 7).

Un brouillon reste dans cette table tant qu'un humain ne l'a pas relu.
À l'approbation, il devient un lemme « written » (ou un lien vers un lemme
existant) avec des sens d'origine ai_draft, publiés et signés par le relecteur.

Revision ID: 0005_definition_drafts
Revises: 0004_search_index_en
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_definition_drafts"
down_revision = "0004_search_index_en"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "definition_drafts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("language", sa.String(2), nullable=False),
        sa.Column("form", sa.String(32), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("proposal", JSONB, nullable=False),
        sa.Column("model", sa.String(60)),
        sa.Column("usage", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("reviewed_by", sa.String(120)),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("review_note", sa.Text),
        sa.Column("lemma_id", sa.Integer, sa.ForeignKey("lemmas.id", ondelete="SET NULL")),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'failed')",
                           name="ck_draft_status"),
    )
    op.create_index("ix_drafts_lang_status", "definition_drafts", ["language", "status"])
    # Un seul brouillon en attente par forme
    op.create_index("ux_drafts_pending_form", "definition_drafts", ["language", "form"], unique=True,
                    postgresql_where=sa.text("status = 'pending'"))
    op.create_index("ix_editorial_changes_row", "editorial_changes", ["table_name", "row_id"])


def downgrade() -> None:
    op.drop_index("ix_editorial_changes_row", table_name="editorial_changes")
    op.drop_table("definition_drafts")
