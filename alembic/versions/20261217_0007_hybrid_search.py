"""Move immutable passages and their original source coordinates into searchable rows."""

import sqlalchemy as sa
from pgvector.sqlalchemy import VECTOR
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "20261217_0007"
down_revision = "20261216_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "material_passages",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "file_id", sa.Uuid, sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("content", JSONB, nullable=False),
        sa.Column("embedding", VECTOR(1024)),
        sa.Column("embedding_model", sa.String(255)),
        sa.Column("retry_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("file_id", "position"),
    )
    op.execute("""
        INSERT INTO material_passages (file_id, position, content)
        SELECT f.id, p.ordinality, p.value
        FROM files f CROSS JOIN LATERAL
            jsonb_array_elements(f.material_passages) WITH ORDINALITY AS p
    """)
    op.drop_column("files", "material_passages")


def downgrade() -> None:
    op.add_column("files", sa.Column("material_passages", JSONB))
    op.execute("""
        UPDATE files SET material_passages = p.items FROM (
            SELECT file_id, jsonb_agg(content ORDER BY position) AS items
            FROM material_passages GROUP BY file_id
        ) p WHERE files.id = p.file_id
    """)
    op.drop_table("material_passages")
