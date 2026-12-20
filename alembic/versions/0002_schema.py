"""Schéma lexical : formes jouables, lemmes, sens, exemples, prononciations, versions.

Revision ID: 0002_schema
Revises: 0001_extensions
Create Date: 2026-12-19 23:57:30.633119
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0002_schema'
down_revision = '0001_extensions'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('dataset_versions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('language', sa.String(length=2), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('stats', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('checks', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('game_list_sha256', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.CheckConstraint("status IN ('draft', 'published', 'archived', 'rejected')", name='ck_version_status'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('language', 'number')
    )
    op.create_table('editorial_changes',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('table_name', sa.String(length=40), nullable=False),
    sa.Column('row_id', sa.BigInteger(), nullable=False),
    sa.Column('before', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('after', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('author', sa.String(length=120), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('game_forms',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('language', sa.String(length=2), nullable=False),
    sa.Column('form', sa.String(length=32), nullable=False),
    sa.Column('length', sa.SmallInteger(), nullable=False),
    sa.Column('points', sa.SmallInteger(), nullable=False),
    sa.Column('alphagram', sa.String(length=32), nullable=False),
    sa.Column('in_game_list', sa.Boolean(), nullable=False),
    sa.Column('front_hooks', sa.String(length=26), nullable=False),
    sa.Column('back_hooks', sa.String(length=26), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('language', 'form')
    )
    op.create_index('ix_game_forms_form_trgm', 'game_forms', ['form'], unique=False, postgresql_using='gin', postgresql_ops={'form': 'gin_trgm_ops'})
    op.create_index('ix_game_forms_lang_alphagram', 'game_forms', ['language', 'alphagram'], unique=False)
    op.create_index('ix_game_forms_lang_length', 'game_forms', ['language', 'length'], unique=False)
    op.create_table('sources',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('code', sa.String(length=40), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('license', sa.String(length=60), nullable=False),
    sa.Column('license_url', sa.Text(), nullable=True),
    sa.Column('version', sa.String(length=60), nullable=False),
    sa.Column('url', sa.Text(), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('imported_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code', 'version')
    )
    op.create_table('lemmas',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('language', sa.String(length=2), nullable=False),
    sa.Column('lemma', sa.String(length=64), nullable=False),
    sa.Column('lemma_key', sa.String(length=64), nullable=False),
    sa.Column('pos', sa.String(length=24), nullable=False),
    sa.Column('gender', sa.String(length=20), nullable=True),
    sa.Column('frequency_per_million', sa.Float(), nullable=True),
    sa.Column('status', sa.String(length=10), nullable=False),
    sa.Column('source_id', sa.Integer(), nullable=True),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('imported', 'reviewed', 'corrected', 'written')", name='ck_lemma_status'),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('language', 'lemma', 'pos')
    )
    op.create_index('ix_lemmas_key_trgm', 'lemmas', ['lemma_key'], unique=False, postgresql_using='gin', postgresql_ops={'lemma_key': 'gin_trgm_ops'})
    op.create_index(op.f('ix_lemmas_lemma_key'), 'lemmas', ['lemma_key'], unique=False)
    op.create_table('inflections',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('game_form_id', sa.Integer(), nullable=False),
    sa.Column('lemma_id', sa.Integer(), nullable=False),
    sa.Column('method', sa.String(length=12), nullable=False),
    sa.Column('features', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('source_id', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['game_form_id'], ['game_forms.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['lemma_id'], ['lemmas.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('game_form_id', 'lemma_id')
    )
    op.create_index('ix_inflections_lemma', 'inflections', ['lemma_id'], unique=False)
    op.create_table('pronunciations',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lemma_id', sa.Integer(), nullable=False),
    sa.Column('ipa', sa.String(length=80), nullable=False),
    sa.Column('variant', sa.String(length=80), nullable=True),
    sa.Column('source_id', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['lemma_id'], ['lemmas.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('lemma_id', 'ipa')
    )
    op.create_table('senses',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('lemma_id', sa.Integer(), nullable=False),
    sa.Column('rank', sa.SmallInteger(), nullable=False),
    sa.Column('definition', sa.Text(), nullable=False),
    sa.Column('tags', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('topics', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('origin', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('source_id', sa.Integer(), nullable=True),
    sa.Column('reviewed_by', sa.String(length=120), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("origin IN ('import', 'ai_draft', 'human')", name='ck_sense_origin'),
    sa.CheckConstraint("status IN ('published', 'pending_review', 'rejected')", name='ck_sense_status'),
    sa.ForeignKeyConstraint(['lemma_id'], ['lemmas.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('lemma_id', 'rank')
    )
    op.create_table('examples',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('sense_id', sa.BigInteger(), nullable=False),
    sa.Column('rank', sa.SmallInteger(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('reference', sa.Text(), nullable=True),
    sa.Column('source_id', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['sense_id'], ['senses.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('sense_id', 'rank')
    )


def downgrade() -> None:
    op.drop_table('examples')
    op.drop_table('senses')
    op.drop_table('pronunciations')
    op.drop_index('ix_inflections_lemma', table_name='inflections')
    op.drop_table('inflections')
    op.drop_index(op.f('ix_lemmas_lemma_key'), table_name='lemmas')
    op.drop_index('ix_lemmas_key_trgm', table_name='lemmas', postgresql_using='gin', postgresql_ops={'lemma_key': 'gin_trgm_ops'})
    op.drop_table('lemmas')
    op.drop_table('sources')
    op.drop_index('ix_game_forms_lang_length', table_name='game_forms')
    op.drop_index('ix_game_forms_lang_alphagram', table_name='game_forms')
    op.drop_index('ix_game_forms_form_trgm', table_name='game_forms', postgresql_using='gin', postgresql_ops={'form': 'gin_trgm_ops'})
    op.drop_table('game_forms')
    op.drop_table('editorial_changes')
    op.drop_table('dataset_versions')
