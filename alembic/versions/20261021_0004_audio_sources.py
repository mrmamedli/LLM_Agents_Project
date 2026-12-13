"""Store audio deadline coordinates and rebuild passage caches with OCR."""

import sqlalchemy as sa

from alembic import op

revision = "20261021_0004"
down_revision = "20261020_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("deadlines", sa.Column("source_start_ms", sa.Integer()))
    op.add_column("deadlines", sa.Column("source_end_ms", sa.Integer()))
    # Existing indexes were created before OCR support. Original files stay in storage.
    op.execute("UPDATE files SET material_passages = NULL WHERE material_passages IS NOT NULL")


def downgrade() -> None:
    # Old readers require every cached passage to have a page number.
    op.execute("UPDATE files SET material_passages = NULL WHERE material_passages IS NOT NULL")
    op.drop_column("deadlines", "source_end_ms")
    op.drop_column("deadlines", "source_start_ms")
