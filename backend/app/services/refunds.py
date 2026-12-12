"""
Returns (resi) on the user's own expenses.

Part of a purchase comes back: 80 € in March, 30 € refunded in April. Booked as
an income it would inflate both sides, +30 of income and 80 of spend. It is an
`expense` with a **positive** amount instead, pointing at the expense through
`refunds_transaction_id`:

- every spend aggregate sums signed values (`net_expense_base()`), so the
  return lowers the spend of the month it arrives in, in its category and
  necessity level, without any query knowing about returns;
- every income aggregate filters `type = 'income'`, so it never counts there;
- cash and net worth go up by the money that came in, as they should.

The month of the return, not the expense's: netting March when the money
arrives in April would rewrite a month already closed (budgets, averages,
reports), the same choice credits made. A category can read negative in a month
where the return outweighs its spend; that is the honest reading.

Not to be confused with a repayment (services/credits.py), which closes money
fronted *for somebody else* and was netted when the expense was booked.
"""

from datetime import date as date_
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Account, Category, Transaction, User


def refunded_by_expense(db: Session, expense_ids: list[UUID]) -> dict[UUID, Decimal]:
    """What live returns have brought back so far, per expense."""
    if not expense_ids:
        return {}
    rows = (
        db.query(Transaction.refunds_transaction_id, func.sum(Transaction.amount))
        .filter(
            Transaction.refunds_transaction_id.in_(expense_ids),
            Transaction.deleted_at.is_(None),
        )
        .group_by(Transaction.refunds_transaction_id)
        .all()
    )
    return {row[0]: Decimal(str(row[1])) for row in rows if row[0] is not None}


def own_share(amount: Decimal, lent_amount: Decimal | None) -> Decimal:
    """The part of an expense that was the user's own, i.e. what can be returned."""
    return abs(amount) - (lent_amount or Decimal("0"))


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def validate_refund(
    db: Session,
    user: User,
    *,
    expense_id: UUID,
    amount: Decimal,
    currency: str,
    on_date: date_,
    exclude_id: UUID | None = None,
) -> Transaction:
    """
    Check a return of `amount` may point at `expense_id` and return that expense.

    Capped at the user's own share: what was fronted for others comes back as
    repayments, and returning more than was spent would make the purchase a
    gain. Same currency, like repayments: a return in another currency would
    need a second conversion to know how much of the spend it undoes.
    `exclude_id` is the return being edited.
    """
    expense = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Transaction.id == expense_id,
            Account.user_id == user.id,
            Transaction.deleted_at.is_(None),
        )
        .first()
    )
    if expense is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expense not found")
    if expense.id == exclude_id:
        raise _unprocessable("A return cannot point at itself")
    if expense.type != "expense" or expense.amount >= 0:
        raise _unprocessable("A return must point at an expense")
    if amount <= 0:
        raise _unprocessable("A return amount must be positive")
    if currency != expense.currency:
        raise _unprocessable(
            f"A return must be in the expense's currency ({expense.currency}, not {currency})"
        )
    if on_date < expense.date:
        raise _unprocessable("A return cannot be dated before the expense it refunds")

    query = db.query(func.coalesce(func.sum(Transaction.amount), 0)).filter(
        Transaction.refunds_transaction_id == expense.id,
        Transaction.deleted_at.is_(None),
    )
    if exclude_id is not None:
        query = query.filter(Transaction.id != exclude_id)
    already = Decimal(str(query.scalar()))
    returnable = own_share(expense.amount, expense.lent_amount)
    if already + amount > returnable:
        raise _unprocessable(
            f"Returns would exceed your own share of the expense ({returnable}); "
            f"{returnable - already} can still be returned"
        )
    return expense


def default_category_id(db: Session, expense: Transaction) -> UUID | None:
    """
    The expense's own category, so the return nets in the same place, if it is
    still a live leaf category; None lets the caller fall back to "Varie".
    """
    if expense.category_id is None:
        return None
    category = db.get(Category, expense.category_id)
    if category is None or category.deleted_at is not None or category.type != "expense":
        return None
    has_children = (
        db.query(Category.id)
        .filter(Category.parent_id == category.id, Category.deleted_at.is_(None))
        .first()
        is not None
    )
    return None if has_children else category.id


def ensure_expense_keeps_covering_refunds(
    db: Session,
    expense: Transaction,
    *,
    new_amount: Decimal,
    new_lent_amount: Decimal | None,
    new_date: date_ | None,
) -> None:
    """
    An expense can't be edited into something its returns contradict: an own
    share below what was already returned, or a date after the first return —
    409, like the same rules on credits.
    """
    refunded = refunded_by_expense(db, [expense.id]).get(expense.id, Decimal("0"))
    if refunded == 0:
        return
    if new_amount >= 0 or own_share(new_amount, new_lent_amount) < refunded:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{refunded} of this expense has been returned — your share of it "
            "cannot go below that",
        )
    if new_date is not None:
        earliest = (
            db.query(func.min(Transaction.date))
            .filter(
                Transaction.refunds_transaction_id == expense.id,
                Transaction.deleted_at.is_(None),
            )
            .scalar()
        )
        if earliest is not None and new_date > earliest:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A return is dated {earliest.isoformat()} — "
                "the expense cannot be moved after it",
            )


def has_live_refunds(db: Session, expense_id: UUID) -> bool:
    return (
        db.query(Transaction.id)
        .filter(
            Transaction.refunds_transaction_id == expense_id, Transaction.deleted_at.is_(None)
        )
        .first()
        is not None
    )
