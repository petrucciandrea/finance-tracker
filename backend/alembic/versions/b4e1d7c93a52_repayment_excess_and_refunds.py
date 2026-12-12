"""inexact repayments (excess) and returns on one's own expenses

Revision ID: b4e1d7c93a52
Revises: a6c2e8f41d97
Create Date: 2026-12-11 12:00:00.000000

Two nullable columns on `transactions`, nothing backfilled:

- `repayment_excess`: the part of a repayment above the credit it closes,
  counted as income (the bank row stays one row).
- `refunds_transaction_id`: a return on one of the user's own expenses, booked
  as an `expense` with a positive amount so it lowers the spend of the month it
  arrives in.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b4e1d7c93a52"
down_revision: str | Sequence[str] | None = "a6c2e8f41d97"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transactions", sa.Column("repayment_excess", sa.Numeric(18, 8), nullable=True)
    )
    op.create_check_constraint(
        "ck_transactions_repayment_excess",
        "transactions",
        "repayment_excess IS NULL OR (repays_transaction_id IS NOT NULL "
        "AND repayment_excess > 0 AND repayment_excess < amount)",
    )

    op.add_column(
        "transactions",
        sa.Column(
            "refunds_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id", name="fk_transactions_refunds_transaction_id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_transactions_refunds_transaction_id", "transactions", ["refunds_transaction_id"]
    )
    op.create_check_constraint(
        "ck_transactions_refund",
        "transactions",
        "refunds_transaction_id IS NULL OR (type = 'expense' AND amount > 0 "
        "AND refunds_transaction_id <> id AND lent_amount IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_transactions_refund", "transactions", type_="check")
    op.drop_index("ix_transactions_refunds_transaction_id", table_name="transactions")
    op.drop_column("transactions", "refunds_transaction_id")
    op.drop_constraint("ck_transactions_repayment_excess", "transactions", type_="check")
    op.drop_column("transactions", "repayment_excess")
