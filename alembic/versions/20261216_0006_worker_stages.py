"""Route files with cached passages directly to the analysis worker."""

import sqlalchemy as sa

from alembic import op

revision = "20261216_0006"
down_revision = "20261216_0005"
branch_labels = None
depends_on = None

active = sa.text("status IN ('uploaded', 'processing')")


def upgrade() -> None:
    op.add_column("files", sa.Column("processing_stage", sa.String(16)))
    op.execute("UPDATE files SET status = 'processed' WHERE status = 'done'")
    op.execute(
        """UPDATE files SET processing_stage = CASE WHEN material_passages IS NULL
           THEN 'extraction' ELSE 'analysis' END
           WHERE status IN ('uploaded', 'processing', 'failed')"""
    )
    # Stop the previous workers before upgrading. Invalidate their leases.
    op.execute(
        """UPDATE files SET run_id = NULL, lease_until = NULL, attempts = 0
           WHERE status IN ('uploaded', 'processing')"""
    )
    op.drop_index("ix_files_queue", table_name="files")
    op.create_index(
        "ix_files_queue", "files", ["processing_stage", "created_at", "id"], postgresql_where=active
    )


def downgrade() -> None:
    op.drop_index("ix_files_queue", table_name="files")
    op.execute(
        """UPDATE files SET status = 'uploaded', run_id = NULL, lease_until = NULL, attempts = 0
           WHERE status = 'processing'"""
    )
    op.drop_column("files", "processing_stage")
    op.create_index("ix_files_queue", "files", ["created_at", "id"], postgresql_where=active)
