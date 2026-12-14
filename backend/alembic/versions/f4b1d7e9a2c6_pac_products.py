"""a PAC is a goal type, its monthly amount the sum of its products

Revision ID: f4b1d7e9a2c6
Revises: e3a8c5f2b7d4
Create Date: 2026-12-14 12:00:00.000000

`savings_goals.pac` marks a long-term goal as a piano di accumulo. Each of its
products is a goal source on a holding (held or not yet) with an amount and a
day of the month: `savings_goal_sources.monthly_amount` / `purchase_day`. The
goal's monthly contribution is their sum, computed on read, so the column
`monthly_contribution` (added by the previous revision, never released) goes:
a stored total would be a second truth to keep in step.

A product can be paused (a rebalance, a lean month): `paused_since` and an
optional `resume_on`. A month whose purchase day falls in the pause asks
nothing for it, and earlier months keep reading as they did.

Goals that had a contribution become PACs, without products yet.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f4b1d7e9a2c6"
down_revision: str | Sequence[str] | None = "e3a8c5f2b7d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "savings_goals",
        sa.Column("pac", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_check_constraint(
        "ck_savings_goals_pac", "savings_goals", "NOT pac OR kind = 'long_term'"
    )
    op.execute("UPDATE savings_goals SET pac = true WHERE monthly_contribution IS NOT NULL")
    op.drop_constraint("ck_savings_goals_monthly_contribution", "savings_goals", type_="check")
    op.drop_column("savings_goals", "monthly_contribution")

    op.add_column(
        "savings_goal_sources",
        sa.Column("monthly_amount", sa.Numeric(18, 2), nullable=True),
    )
    op.add_column(
        "savings_goal_sources",
        sa.Column("purchase_day", sa.SmallInteger(), nullable=True),
    )
    # A product on pause (a rebalance, a lean month): from a date, until an
    # optional one. A month whose purchase day falls in it asks nothing.
    op.add_column("savings_goal_sources", sa.Column("paused_since", sa.Date(), nullable=True))
    op.add_column("savings_goal_sources", sa.Column("resume_on", sa.Date(), nullable=True))
    op.create_check_constraint(
        "ck_savings_goal_sources_pac_product",
        "savings_goal_sources",
        "(monthly_amount IS NULL AND purchase_day IS NULL)"
        " OR (asset_id IS NOT NULL AND monthly_amount > 0"
        " AND purchase_day BETWEEN 1 AND 31)",
    )
    op.create_check_constraint(
        "ck_savings_goal_sources_pause",
        "savings_goal_sources",
        "(paused_since IS NULL AND resume_on IS NULL)"
        " OR (monthly_amount IS NOT NULL AND paused_since IS NOT NULL"
        " AND (resume_on IS NULL OR resume_on > paused_since))",
    )


def downgrade() -> None:
    op.add_column(
        "savings_goals",
        sa.Column("monthly_contribution", sa.Numeric(18, 2), nullable=True),
    )
    # The total comes back from the products, before their columns go; a PAC
    # without any has none.
    op.execute(
        """
        UPDATE savings_goals g SET monthly_contribution = s.total
        FROM (
            SELECT goal_id, SUM(monthly_amount) AS total FROM savings_goal_sources
            WHERE deleted_at IS NULL AND monthly_amount IS NOT NULL GROUP BY goal_id
        ) s
        WHERE s.goal_id = g.id AND g.pac
        """
    )
    op.create_check_constraint(
        "ck_savings_goals_monthly_contribution",
        "savings_goals",
        "monthly_contribution IS NULL OR (kind = 'long_term' AND monthly_contribution > 0)",
    )
    op.drop_constraint("ck_savings_goals_pac", "savings_goals", type_="check")
    op.drop_column("savings_goals", "pac")

    op.drop_constraint("ck_savings_goal_sources_pause", "savings_goal_sources", type_="check")
    op.drop_constraint(
        "ck_savings_goal_sources_pac_product", "savings_goal_sources", type_="check"
    )
    for column in ("resume_on", "paused_since", "purchase_day", "monthly_amount"):
        op.drop_column("savings_goal_sources", column)
