"""
Counting a giroconto toward a savings goal: the `savings_allocations` rows.

An allocation says "this money was this month's saving for that goal". The
cascade reads them to know how much of the quota is already placed and how
much of a monthly contribution was already paid in. They used to be written
only by executing a suggestion; a PAC paid by hand (the giroconto form) left
none, so the plan kept offering the same money again. Linking that giroconto
writes the same row the execute endpoint would have.

Only the **incoming leg of a linked giroconto** qualifies: a pair's amount and
date can't be edited (409), so the row's frozen amount stays true. Unpaired
transfers are opening balances and portfolio cash legs — not savings.
"""

from datetime import date as date_
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session, selectinload

from app.models import Account, SavingsAllocation, SavingsGoal, Transaction, User
from app.schemas import GoalMonthTransfers, GoalTransferRow
from app.services.periods import month_start, period_bounds
from app.services.waterfall import active_sources


def get_owned_goal(db: Session, goal_id: UUID, user: User) -> SavingsGoal:
    goal = (
        db.query(SavingsGoal)
        .options(selectinload(SavingsGoal.sources))
        .filter(
            SavingsGoal.id == goal_id,
            SavingsGoal.user_id == user.id,
            SavingsGoal.deleted_at.is_(None),
        )
        .first()
    )
    if goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Savings goal not found")
    return goal


def goal_accounts(goal: SavingsGoal) -> set[UUID]:
    """Every account the goal draws on: its cash sources and its holdings' accounts."""
    return {s.account_id for s in active_sources(goal)}


def _allocated_legs(db: Session, leg_ids: list[UUID]) -> set[UUID]:
    if not leg_ids:
        return set()
    rows = (
        db.query(SavingsAllocation.transaction_id)
        .filter(
            SavingsAllocation.transaction_id.in_(leg_ids),
            SavingsAllocation.deleted_at.is_(None),
        )
        .all()
    )
    return {row._mapping["transaction_id"] for row in rows}


def record_allocation(
    db: Session, user: User, goal: SavingsGoal, leg: Transaction
) -> SavingsAllocation:
    """
    Count `leg` (the giroconto's incoming leg) for `goal`, in the month of its
    date. Flushes, never commits: the caller owns the transaction, so the
    execute batch and the giroconto form stay all-or-nothing.
    """
    if goal.completed_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"«{goal.name}» was already reached",
        )
    if (
        leg.type != "transfer"
        or leg.amount <= 0
        or leg.counterpart_transaction_id is None
        or leg.deleted_at is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only the incoming leg of a giroconto can count toward a goal",
        )
    if leg.account_id not in goal_accounts(goal):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"This giroconto doesn't land on an account of «{goal.name}»",
        )
    if _allocated_legs(db, [leg.id]):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This giroconto already counts toward a goal",
        )

    allocation = SavingsAllocation(
        user_id=user.id,
        goal_id=goal.id,
        transaction_id=leg.id,
        period_start=month_start(leg.date),
        amount_base_currency=abs(leg.amount_base_currency),
    )
    db.add(allocation)
    db.flush()
    return allocation


def get_owned_incoming_leg(db: Session, user: User, transaction_id: UUID) -> Transaction:
    leg = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Transaction.id == transaction_id,
            Transaction.deleted_at.is_(None),
            Account.user_id == user.id,
        )
        .first()
    )
    if leg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found")
    if leg.type == "transfer" and leg.amount < 0 and leg.counterpart_transaction_id is not None:
        # The list shows a giroconto as one row (the outgoing leg): accept
        # that id too and count the leg that arrives.
        other = db.get(Transaction, leg.counterpart_transaction_id)
        if other is not None and other.deleted_at is None:
            return other
    return leg


def month_transfers(
    db: Session, user: User, goal: SavingsGoal, on_date: date_
) -> GoalMonthTransfers:
    """What already counts toward the goal in `on_date`'s month, and what could."""
    start = month_start(on_date)
    counted = (
        db.query(SavingsAllocation, Transaction)
        .join(Transaction, Transaction.id == SavingsAllocation.transaction_id)
        .filter(
            SavingsAllocation.user_id == user.id,
            SavingsAllocation.goal_id == goal.id,
            SavingsAllocation.period_start == start,
            SavingsAllocation.deleted_at.is_(None),
        )
        .order_by(Transaction.date.desc())
        .all()
    )
    free = candidates(db, user, goal, on_date)
    legs = [leg for _, leg in counted] + free
    sources = _source_account_names(db, legs)
    return GoalMonthTransfers(
        period_start=start,
        counted=[_row(leg, sources, allocation.id) for allocation, leg in counted],
        candidates=[_row(leg, sources, None) for leg in free],
    )


def _source_account_names(db: Session, legs: list[Transaction]) -> dict[UUID, str]:
    """Incoming leg id → the name of the account the money left."""
    other_ids = [leg.counterpart_transaction_id for leg in legs if leg.counterpart_transaction_id]
    if not other_ids:
        return {}
    rows = (
        db.query(Transaction.counterpart_transaction_id, Account.name)
        .join(Account, Account.id == Transaction.account_id)
        .filter(Transaction.id.in_(other_ids))
        .all()
    )
    return {row._mapping["counterpart_transaction_id"]: row._mapping["name"] for row in rows}


def _row(leg: Transaction, sources: dict[UUID, str], allocation_id: UUID | None) -> GoalTransferRow:
    return GoalTransferRow(
        allocation_id=allocation_id,
        transaction_id=leg.id,
        date=leg.date,
        amount=leg.amount,
        currency=leg.currency,
        from_account_name=sources.get(leg.id),
        description=leg.description,
    )


def candidates(db: Session, user: User, goal: SavingsGoal, on_date: date_) -> list[Transaction]:
    """Giroconti landing on the goal's accounts in `on_date`'s month, counted for no goal yet."""
    accounts = goal_accounts(goal)
    if not accounts:
        return []
    start, end = period_bounds("monthly", on_date)
    legs = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Account.user_id == user.id,
            Transaction.account_id.in_(accounts),
            Transaction.deleted_at.is_(None),
            Transaction.type == "transfer",
            Transaction.amount > 0,
            Transaction.counterpart_transaction_id.is_not(None),
            Transaction.date >= start,
            Transaction.date <= end,
        )
        .order_by(Transaction.date.desc(), Transaction.created_at.desc())
        .all()
    )
    taken = _allocated_legs(db, [leg.id for leg in legs])
    return [leg for leg in legs if leg.id not in taken]
