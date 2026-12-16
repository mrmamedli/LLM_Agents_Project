"""Use file rows as durable jobs with renewable leases."""

import sqlalchemy as sa

from alembic import op

revision = "20261216_0005"
down_revision = "20261021_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("files", sa.Column("run_id", sa.Uuid()))
    op.add_column("files", sa.Column("lease_until", sa.DateTime(timezone=True)))
    op.add_column("files", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))
    # Stop old API processes before upgrading. They cannot renew a lease.
    op.execute("UPDATE files SET status = 'uploaded' WHERE status = 'processing'")
    op.create_index(
        "ix_files_queue",
        "files",
        ["created_at", "id"],
        postgresql_where=sa.text("status IN ('uploaded', 'processing')"),
    )


def downgrade() -> None:
    op.drop_index("ix_files_queue", table_name="files")
    op.execute("UPDATE files SET status = 'uploaded' WHERE status = 'processing'")
    op.drop_column("files", "attempts")
    op.drop_column("files", "lease_until")
    op.drop_column("files", "run_id")
