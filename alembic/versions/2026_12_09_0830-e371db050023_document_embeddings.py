"""document embeddings

Revision ID: e371db050023
Revises: c9836a40b799
Create Date: 2026-12-09 08:30:39.814727

"""
from typing import Sequence, Union

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e371db050023'
down_revision: Union[str, Sequence[str], None] = 'c9836a40b799'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # pgvector ships with the database image (pgvector/pgvector); enable it in this database.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # Nullable: existing chunks get their embedding from the backfill at app startup.
    op.add_column('document_chunks', sa.Column('embedding', pgvector.sqlalchemy.Vector(dim=384), nullable=True))
    op.create_index(
        'ix_document_chunks_embedding', 'document_chunks', ['embedding'], unique=False,
        postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'},
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_document_chunks_embedding', table_name='document_chunks')
    op.drop_column('document_chunks', 'embedding')
    # The extension stays: other databases or objects may use it.
