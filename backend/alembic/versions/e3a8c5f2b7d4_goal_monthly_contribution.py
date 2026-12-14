"""a fixed monthly contribution on long-term goals: savings_goals.monthly_contribution

Revision ID: e3a8c5f2b7d4
Revises: d5b9e3f1a7c2
Create Date: 2026-12-13 12:00:00.000000

A PAC is a fixed amount a month, not "whatever is left". With a contribution
the cascade asks that much (less what was already put in this month) and moves
on, so several long-term goals can be fed beside the open-ended one.

Nullable, so rows the old code writes during the deploy window simply have no
contribution.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3a8c5f2b7d4"
down_revision: str | Sequence[str] | None = "d5b9e3f1a7c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "savings_goals",
        sa.Column("monthly_contribution", sa.Numeric(18, 2), nullable=True),
    )
    op.create_check_constraint(
        "ck_savings_goals_monthly_contribution",
        "savings_goals",
        "monthly_contribution IS NULL OR (kind = 'long_term' AND monthly_contribution > 0)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_savings_goals_monthly_contribution", "savings_goals", type_="check"
    )
    op.drop_column("savings_goals", "monthly_contribution")
