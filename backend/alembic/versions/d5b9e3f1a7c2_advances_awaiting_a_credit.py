"""money received ahead of a spend fronted for others: transactions.awaiting_credit

Revision ID: d5b9e3f1a7c2
Revises: c7f2a9e4d1b8
Create Date: 2026-12-12 17:00:00.000000

A friend hands over the money today for a dinner next week. Until the expense
exists the income is an *advance*: not income, and in net worth a debt toward
the friend (cash went up, nothing was spent yet). Linking it to the expense
makes it an ordinary repayment, dated before the expense.

Nullable-free with a server default, so rows the old code inserts during the
deploy window simply read as "not an advance".
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d5b9e3f1a7c2"
down_revision: str | Sequence[str] | None = "c7f2a9e4d1b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transactions",
        sa.Column("awaiting_credit", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_check_constraint(
        "ck_transactions_awaiting_credit",
        "transactions",
        "NOT awaiting_credit OR (type = 'income' AND repayment_excess IS NULL "
        "AND refunds_transaction_id IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transactions_awaiting_credit", "transactions", type_="check")
    op.drop_column("transactions", "awaiting_credit")
