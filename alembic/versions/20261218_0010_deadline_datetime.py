"""Store deadlines as instants while retaining date-only calendar events."""

import sqlalchemy as sa

from alembic import op
from studyhub_core.config import get_settings

revision = "20261218_0010"
down_revision = "20261217_0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "deadlines",
        sa.Column("is_all_day", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.execute("UPDATE deadlines SET is_all_day = true WHERE length(due_date) = 10")
    # Local timestamps use the calendar timezone. Explicit ISO offsets take precedence.
    zone = get_settings().calendar_timezone.key
    op.execute(sa.text("SELECT set_config('TimeZone', :zone, true)").bindparams(zone=zone))
    op.alter_column(
        "deadlines",
        "due_date",
        existing_type=sa.String(64),
        type_=sa.DateTime(timezone=True),
        postgresql_using=(
            "CASE WHEN is_all_day THEN due_date::date::timestamp AT TIME ZONE 'UTC' "
            "ELSE due_date::timestamptz END"
        ),
    )
    op.add_column("files", sa.Column("upload_timezone", sa.String(128), nullable=True))

def downgrade() -> None:
    op.alter_column(
        "deadlines",
        "due_date",
        existing_type=sa.DateTime(timezone=True),
        type_=sa.String(64),
        postgresql_using=(
            "CASE WHEN is_all_day THEN to_char(due_date AT TIME ZONE 'UTC', 'YYYY-MM-DD') "
            """ELSE to_char(due_date AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') END"""
        ),
    )
    op.drop_column("deadlines", "is_all_day")
    op.drop_column("files", "upload_timezone")