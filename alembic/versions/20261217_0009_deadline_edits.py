"""Preserve edits to extracted deadlines across reanalysis."""

import sqlalchemy as sa

from alembic import op

revision = "20261217_0009"
down_revision = "20261217_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "deadlines",
        sa.Column("date_edited", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    # The worker only assigns detected or needs_confirmation.
    op.execute(
        "UPDATE deadlines SET date_edited = true "
        "WHERE NOT is_manual AND status IN ('confirmed', 'undefined')"
    )


def downgrade() -> None:
    op.drop_column("deadlines", "date_edited")
