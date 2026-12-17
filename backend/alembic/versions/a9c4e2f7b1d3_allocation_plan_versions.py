"""the plan's percentages are versioned by month

Revision ID: a9c4e2f7b1d3
Revises: f4b1d7e9a2c6
Create Date: 2026-12-17 12:00:00.000000

Editing the 50/25/15/10 rewrote how every past month read. Each change is now
also stored with the month it applies from, and a past month reads the
percentages it had. Nothing is backfilled: what the percentages were before
today isn't known, and a user with no version reads the live plan everywhere,
which is exactly what they saw until now. The first edit freezes it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a9c4e2f7b1d3"
down_revision: str | Sequence[str] | None = "f4b1d7e9a2c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "allocation_plan_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("pct_primary", sa.Numeric(5, 2), nullable=False),
        sa.Column("pct_useful", sa.Numeric(5, 2), nullable=False),
        sa.Column("pct_discretionary", sa.Numeric(5, 2), nullable=False),
        sa.Column("pct_savings", sa.Numeric(5, 2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "pct_primary + pct_useful + pct_discretionary + pct_savings = 100",
            name="ck_allocation_plan_versions_percentages_sum",
        ),
        sa.CheckConstraint(
            "extract(day from valid_from) = 1",
            name="ck_allocation_plan_versions_month_start",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "valid_from", name="uq_allocation_plan_versions_month"),
    )
    op.create_index(
        "ix_allocation_plan_versions_user_id", "allocation_plan_versions", ["user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_allocation_plan_versions_user_id", table_name="allocation_plan_versions")
    op.drop_table("allocation_plan_versions")
