"""one repayment can close several credits: repayment_links

Revision ID: c7f2a9e4d1b8
Revises: b4e1d7c93a52
Create Date: 2026-12-12 10:00:00.000000

A friend who pays back three dinners at once makes one bank movement. Until now
a repayment pointed at a single expense (`transactions.repays_transaction_id`);
`repayment_links` holds one row per credit it closes, with how much.

Every existing repayment gets its link here (amount = amount − excess). The old
column stays, unread by the new code, so the code still running during the
deploy window keeps working (migrations run first); a later migration drops it,
after re-linking any repayment that old code wrote in that window. The excess
CHECK no longer requires the old column: a repayment is now "has links".
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7f2a9e4d1b8"
down_revision: str | Sequence[str] | None = "b4e1d7c93a52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "repayment_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "repayment_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id"),
            nullable=False,
        ),
        sa.Column(
            "expense_transaction_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("transactions.id"),
            nullable=False,
        ),
        sa.Column("amount", sa.Numeric(18, 8), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("amount > 0", name="ck_repayment_links_amount"),
        sa.CheckConstraint(
            "repayment_transaction_id <> expense_transaction_id",
            name="ck_repayment_links_not_self",
        ),
    )
    op.create_index(
        "ix_repayment_links_repayment_transaction_id",
        "repayment_links",
        ["repayment_transaction_id"],
    )
    op.create_index(
        "ix_repayment_links_expense_transaction_id", "repayment_links", ["expense_transaction_id"]
    )
    op.create_index(
        "uq_repayment_links_live_pair",
        "repayment_links",
        ["repayment_transaction_id", "expense_transaction_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # Soft-deleted repayments get a soft-deleted link: retention purges the
    # pair together, and the history stays readable meanwhile.
    op.execute(
        """
        INSERT INTO repayment_links
            (id, repayment_transaction_id, expense_transaction_id, amount, created_at, deleted_at)
        SELECT gen_random_uuid(), t.id, t.repays_transaction_id,
               t.amount - COALESCE(t.repayment_excess, 0), t.created_at, t.deleted_at
        FROM transactions t
        WHERE t.repays_transaction_id IS NOT NULL
        """
    )

    op.drop_constraint("ck_transactions_repayment_excess", "transactions", type_="check")
    op.create_check_constraint(
        "ck_transactions_repayment_excess",
        "transactions",
        "repayment_excess IS NULL OR "
        "(type = 'income' AND repayment_excess > 0 AND repayment_excess < amount)",
    )


def downgrade() -> None:
    # Only single-credit repayments fit the old column; a repayment of several
    # credits keeps its first one (by expense date) and loses the others.
    op.execute(
        """
        UPDATE transactions t
        SET repays_transaction_id = first_link.expense_transaction_id
        FROM (
            SELECT DISTINCT ON (l.repayment_transaction_id)
                   l.repayment_transaction_id, l.expense_transaction_id
            FROM repayment_links l
            JOIN transactions e ON e.id = l.expense_transaction_id
            WHERE l.deleted_at IS NULL
            ORDER BY l.repayment_transaction_id, e.date
        ) first_link
        WHERE t.id = first_link.repayment_transaction_id
        """
    )
    op.drop_constraint("ck_transactions_repayment_excess", "transactions", type_="check")
    op.execute(
        "UPDATE transactions SET repayment_excess = NULL "
        "WHERE repayment_excess IS NOT NULL AND repays_transaction_id IS NULL"
    )
    op.create_check_constraint(
        "ck_transactions_repayment_excess",
        "transactions",
        "repayment_excess IS NULL OR (repays_transaction_id IS NOT NULL "
        "AND repayment_excess > 0 AND repayment_excess < amount)",
    )
    op.drop_index("uq_repayment_links_live_pair", table_name="repayment_links")
    op.drop_index("ix_repayment_links_expense_transaction_id", table_name="repayment_links")
    op.drop_index("ix_repayment_links_repayment_transaction_id", table_name="repayment_links")
    op.drop_table("repayment_links")
