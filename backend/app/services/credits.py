"""
Credits: spend fronted for other people.

An expense can say how much of it was `lent_amount`, i.e. paid on behalf of
others (a dinner on your card, friends hand back cash). Two consequences, kept
here so they can't drift apart:

- The spend counts only the user's own share, *immediately* and in the month of
  the expense. Waiting for the money to come back would rewrite closed months.
- What hasn't come back yet is a credit — an asset in net worth, never in cash
  (it doesn't extend the survival budget's runway or fund a waterfall rung).

When the money arrives it is an `income` with one `RepaymentLink` per credit it
closes (a friend may pay back several dinners at once, in one bank movement,
kept as one row). It moves cash and closes the credits; it is not income, so
every income aggregate leaves it out.

Money can also come *before* the spend (a friend pays today for next week's
dinner): an income `awaiting_credit` is an advance, not income and, in net
worth, a debt toward the friend until it is linked to the expense. A repayment
may therefore be dated before its expense; until the expense date the ledger
reads that money as held for others, not as a credit closed.

Repayments are rarely exact. One that is a little *over* the open credits keeps
the whole bank movement on one row and records the part above them as
`repayment_excess`: that part is income, the rest closes the credits. One that
is *under* can close them anyway (`close_shortfall`): the missing part becomes
the user's own spend through the same offset pair as a credit settled in kind.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from datetime import date as date_
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, aliased

from app.models import Account, RepaymentLink, Transaction, User
from app.services.exchange_rates import ExchangeRateUnavailable, get_rate
from app.services.ownership import (
    ensure_account_open_on,
    get_or_create_misc_category,
    get_or_create_refunds_category,
    get_owned_leaf_category,
)
from app.services.refunds import default_category_id, refunded_by_expense

Links = Sequence[tuple[UUID, Decimal]]


def net_expense_base() -> Any:
    """
    SQL expression: an expense's `amount_base_currency` minus the share fronted
    for others. Same frozen rate as the full amount — the share is a fraction
    of the same conversion — so nothing here ever reads a live rate.

    Use it wherever expense spend is summed. For a row with no `lent_amount`
    it is exactly `amount_base_currency`; the COALESCE only guards a zero
    amount, where the fraction would divide by zero.
    """
    amount = func.abs(Transaction.amount)
    own_share = amount - func.coalesce(Transaction.lent_amount, 0)
    return func.coalesce(
        Transaction.amount_base_currency * own_share / func.nullif(amount, 0),
        Transaction.amount_base_currency,
    )


def is_repayment(transaction: Any = Transaction) -> Any:
    """SQL filter: the row closes at least one credit (has a live link)."""
    return exists().where(
        RepaymentLink.repayment_transaction_id == transaction.id,
        RepaymentLink.deleted_at.is_(None),
    )


def closed_amount(expense: Any = Transaction) -> Any:
    """SQL scalar: what live repayments have closed on `expense` (0 if nothing)."""
    repayment = aliased(Transaction)
    return (
        select(func.coalesce(func.sum(RepaymentLink.amount), 0))
        .join(repayment, repayment.id == RepaymentLink.repayment_transaction_id)
        .where(
            RepaymentLink.expense_transaction_id == expense.id,
            RepaymentLink.deleted_at.is_(None),
            repayment.deleted_at.is_(None),
        )
        .scalar_subquery()
    )


def kind_filter(kind: str) -> Any:
    """SQL filter for a `TransactionKind` value (see the schema)."""
    if kind == "income":
        return (Transaction.type == "income") & counts_as_income()
    if kind == "lent":
        return (Transaction.type == "expense") & Transaction.lent_amount.isnot(None)
    if kind == "open_credit":
        return (
            (Transaction.type == "expense")
            & Transaction.lent_amount.isnot(None)
            & (Transaction.lent_amount > closed_amount())
        )
    if kind == "repayment":
        return (Transaction.type == "income") & is_repayment()
    if kind == "advance":
        return Transaction.awaiting_credit.is_(True)
    if kind == "refund":
        return Transaction.refunds_transaction_id.isnot(None)
    raise ValueError(kind)


def income_counted_base() -> Any:
    """
    SQL expression: what an income row adds to income, in base currency. A
    plain income counts in full; a repayment counts only its excess, at its own
    frozen rate, so no live rate is read. The income side's counterpart of
    `net_expense_base()`.

    Always pair it with `counts_as_income()` in the filter: that is what keeps
    repayments without an excess out. Only a repayment carries an excess, so
    the CASE needs no link lookup of its own.
    """
    return func.coalesce(
        Transaction.repayment_excess * Transaction.exchange_rate,
        Transaction.amount_base_currency,
    )


def counts_as_income() -> Any:
    """
    SQL filter: an income row that contributes something to income. Neither a
    repayment (save its excess) nor an advance waiting for its credit is.
    """
    return (
        ~is_repayment() & Transaction.awaiting_credit.is_(False)
    ) | Transaction.repayment_excess.isnot(None)


def _live_links() -> tuple[Any, Any]:
    """(repayment alias, filter) for queries over the links of live repayments."""
    repayment = aliased(Transaction)
    return repayment, (
        (repayment.id == RepaymentLink.repayment_transaction_id),
        RepaymentLink.deleted_at.is_(None),
        repayment.deleted_at.is_(None),
    )


def repaid_by_expense(
    db: Session, expense_ids: Sequence[UUID], *, exclude_repayment_id: UUID | None = None
) -> dict[UUID, Decimal]:
    """What live repayments have closed so far, per expense."""
    if not expense_ids:
        return {}
    repayment, (on, *live) = _live_links()
    query = (
        db.query(RepaymentLink.expense_transaction_id, func.sum(RepaymentLink.amount))
        .join(repayment, on)
        .filter(RepaymentLink.expense_transaction_id.in_(expense_ids), *live)
    )
    if exclude_repayment_id is not None:
        query = query.filter(repayment.id != exclude_repayment_id)
    rows = query.group_by(RepaymentLink.expense_transaction_id).all()
    return {row[0]: Decimal(str(row[1])) for row in rows}


def links_of(db: Session, repayment_ids: Sequence[UUID]) -> dict[UUID, list[tuple[UUID, Decimal]]]:
    """The credits each repayment closes, oldest expense first."""
    if not repayment_ids:
        return {}
    expense = aliased(Transaction)
    rows = (
        db.query(
            RepaymentLink.repayment_transaction_id,
            RepaymentLink.expense_transaction_id,
            RepaymentLink.amount,
        )
        .join(expense, expense.id == RepaymentLink.expense_transaction_id)
        .filter(
            RepaymentLink.repayment_transaction_id.in_(repayment_ids),
            RepaymentLink.deleted_at.is_(None),
        )
        .order_by(expense.date, expense.created_at)
        .all()
    )
    result: dict[UUID, list[tuple[UUID, Decimal]]] = {}
    for repayment_id, expense_id, amount in rows:
        result.setdefault(repayment_id, []).append((expense_id, Decimal(str(amount))))
    return result


def has_links(db: Session, repayment_id: UUID) -> bool:
    return bool(links_of(db, [repayment_id]))


def set_links(db: Session, repayment: Transaction, links: Links) -> None:
    """
    Replace what `repayment` closes. The old links are soft-deleted rather than
    edited, so retention purges them like the rest. Flushes, doesn't commit;
    validation is the caller's (`validate_repayment_links`).
    """
    if repayment.id is None:
        db.flush()
    db.query(RepaymentLink).filter(
        RepaymentLink.repayment_transaction_id == repayment.id,
        RepaymentLink.deleted_at.is_(None),
    ).update({RepaymentLink.deleted_at: datetime.now(UTC)}, synchronize_session=False)
    for expense_id, amount in links:
        db.add(
            RepaymentLink(
                repayment_transaction_id=repayment.id,
                expense_transaction_id=expense_id,
                amount=amount,
            )
        )
    # The pre-links column must not keep pointing anywhere once the links say
    # something else (see the model).
    repayment.legacy_repays_transaction_id = None
    if links:
        # An advance that found its credit is an ordinary repayment from now on.
        repayment.awaiting_credit = False
    db.flush()


def retire_links(db: Session, repayment_id: UUID) -> None:
    """Soft-delete a deleted repayment's links (retention then purges both)."""
    db.query(RepaymentLink).filter(
        RepaymentLink.repayment_transaction_id == repayment_id,
        RepaymentLink.deleted_at.is_(None),
    ).update({RepaymentLink.deleted_at: datetime.now(UTC)}, synchronize_session=False)


def attach_repaid(db: Session, transactions: list[Transaction]) -> None:
    """
    Fill `repaid_amount` (credits) and `refunded_amount` (returns) on the
    expenses in a response, and `repays` on the incomes, one query each for the
    whole page. They are not columns, so they are set on the instance; every
    response containing a transaction must go through here, or a value left by
    an earlier request in the same session would be served stale.
    """
    lent = [t for t in transactions if t.lent_amount is not None]
    repaid = repaid_by_expense(db, [t.id for t in lent])
    spends = [t for t in transactions if t.type == "expense" and t.amount < 0]
    refunded = refunded_by_expense(db, [t.id for t in spends])
    links = links_of(db, [t.id for t in transactions if t.type == "income"])
    for transaction in transactions:
        repaid_value = (
            repaid.get(transaction.id, Decimal("0"))
            if transaction.lent_amount is not None
            else None
        )
        refunded_value = (
            refunded.get(transaction.id, Decimal("0"))
            if transaction.type == "expense" and transaction.amount < 0
            else None
        )
        setattr(transaction, "repaid_amount", repaid_value)  # noqa: B010 — see docstring
        setattr(transaction, "refunded_amount", refunded_value)  # noqa: B010
        repays = tuple(
            {"expense_id": expense_id, "amount": amount}
            for expense_id, amount in links.get(transaction.id, ())
        )
        setattr(transaction, "repays", repays)  # noqa: B010


def open_credit_expenses(db: Session, user: User) -> list[Transaction]:
    """Expenses that still have money to come back, oldest first."""
    expenses = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Account.user_id == user.id,
            Transaction.deleted_at.is_(None),
            Transaction.type == "expense",
            Transaction.lent_amount.isnot(None),
        )
        .order_by(Transaction.date.desc())
        .all()
    )
    repaid = repaid_by_expense(db, [t.id for t in expenses])
    open_ones = [
        t
        for t in expenses
        if t.lent_amount is not None and t.lent_amount - repaid.get(t.id, Decimal("0")) > 0
    ]
    attach_repaid(db, open_ones)
    return open_ones


def pending_advances(db: Session, user: User) -> list[Transaction]:
    """Money received ahead of a spend that isn't linked to one yet, oldest first."""
    advances = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Account.user_id == user.id,
            Transaction.deleted_at.is_(None),
            Transaction.awaiting_credit.is_(True),
        )
        .order_by(Transaction.date, Transaction.created_at)
        .all()
    )
    attach_repaid(db, advances)
    return advances


# ---------------------------------------------------------------------------
# Rules for writing
# ---------------------------------------------------------------------------

def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)


def _get_credit_expense(db: Session, user: User, expense_id: UUID) -> Transaction:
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
    if expense.type != "expense" or expense.lent_amount is None:
        raise _unprocessable(
            "A repayment must point at an expense with an amount fronted for others"
        )
    return expense


def validate_repayment_links(
    db: Session,
    user: User,
    *,
    links: Links,
    amount: Decimal,
    currency: str,
    exclude_id: UUID | None = None,
) -> Decimal | None:
    """
    Check an income of `amount` may close these credits, and return its excess
    (what is left above the links, None if nothing).

    Same currency only: each credit is valued with its expense's own frozen
    rate, and a repayment in another currency would need a second conversion
    to know how much of the credit it closes (same constraint as giroconti).
    `exclude_id` is the repayment being edited, so it isn't counted twice
    against the caps. Any date: money handed over ahead of the spend is a
    repayment dated before its expense (see the module docstring).

    An excess is accepted only when every credit closes *exactly*: money above
    a credit still partly open would simply be more repayment, and an excess
    left on a repayment that doesn't close its credits would count as income
    twice over once the rest came back.
    """
    if not links:
        raise _unprocessable("A repayment must close at least one credit")
    expense_ids = [expense_id for expense_id, _ in links]
    if len(set(expense_ids)) != len(expense_ids):
        raise _unprocessable("A credit appears twice in the same repayment")
    if amount <= 0:
        raise _unprocessable("A repayment amount must be positive")
    if any(link_amount <= 0 for _, link_amount in links):
        raise _unprocessable("Each credit closed must get a positive amount")
    closed = sum((link_amount for _, link_amount in links), Decimal("0"))
    if closed > amount:
        raise _unprocessable(
            f"The credits closed ({closed}) add up to more than the repayment ({amount})"
        )
    excess = amount - closed if closed < amount else None

    already = repaid_by_expense(db, expense_ids, exclude_repayment_id=exclude_id)
    for expense_id, link_amount in links:
        expense = _get_credit_expense(db, user, expense_id)
        label = f"«{expense.description}»" if expense.description else "the expense"
        if currency != expense.currency:
            raise _unprocessable(
                f"A repayment must be in the currency of {label} "
                f"({expense.currency}, not {currency})"
            )
        assert expense.lent_amount is not None  # _get_credit_expense checked it
        still_open = expense.lent_amount - already.get(expense.id, Decimal("0"))
        if link_amount > still_open:
            raise _unprocessable(
                f"Repayments would exceed the amount fronted on {label} "
                f"({expense.lent_amount}); {still_open} is still open — "
                "record the rest as an excess"
            )
        if excess is not None and link_amount != still_open:
            raise _unprocessable(
                f"An excess is only the part above the open credits: every credit must "
                f"close exactly ({still_open} is open on {label})"
            )
    return excess


def validate_repayment(
    db: Session,
    user: User,
    *,
    expense_id: UUID,
    amount: Decimal,
    currency: str,
    exclude_id: UUID | None = None,
    excess: Decimal | None = None,
) -> Transaction:
    """
    The single-credit case of `validate_repayment_links`: `amount − excess`
    closes `expense_id`. Returns the expense.
    """
    if excess is not None and not Decimal("0") < excess < amount:
        raise _unprocessable("The excess must be positive and smaller than the repayment")
    validate_repayment_links(
        db,
        user,
        links=[(expense_id, amount - (excess or Decimal("0")))],
        amount=amount,
        currency=currency,
        exclude_id=exclude_id,
    )
    return _get_credit_expense(db, user, expense_id)


def open_credit_of(db: Session, expense: Transaction) -> Decimal:
    """What is still to come back on `expense` (0 if it fronted nothing)."""
    if expense.lent_amount is None:
        return Decimal("0")
    repaid = repaid_by_expense(db, [expense.id]).get(expense.id, Decimal("0"))
    return max(Decimal("0"), expense.lent_amount - repaid)


def close_shortfall(
    db: Session,
    user: User,
    repayment: Transaction,
    *,
    category_id: UUID | None,
) -> list[tuple[Transaction, Transaction]]:
    """
    The friend paid back a little less and the user calls it even: what is
    still open on each credit `repayment` closes becomes the user's own spend,
    in the repayment's month, on its account (an offset pair per credit, so
    cash doesn't move). Credits with nothing open write nothing. Flushes,
    doesn't commit.

    The spend goes to `category_id`, or else to each credit's own category
    (the dinner's "Ristoranti"), or "Varie". The pairs' rate is the
    repayment's own (same account currency, same date), already in the cache
    from writing the repayment, so this reads no new rate halfway through.
    """
    db.flush()  # the repayment's links must count in what is still open
    links = links_of(db, [repayment.id]).get(repayment.id, [])
    if not links:
        raise _unprocessable("Only a repayment can close the rest of its credits")
    pairs = []
    for expense_id, _ in links:
        expense = db.get(Transaction, expense_id)
        if expense is None:
            continue
        remainder = open_credit_of(db, expense)
        if remainder <= 0:
            continue
        pairs.append(
            create_offset(
                db,
                user,
                credit_expense_id=expense.id,
                account=repayment.account,
                amount=remainder,
                on_date=repayment.date,
                description=f"Differenza rimborso: {expense.description or 'credito'}",
                category_id=(
                    category_id
                    if category_id is not None
                    else default_category_id(db, expense)
                ),
                necessity_level_override=None,
            )
        )
    return pairs


def settle_advances(
    db: Session, user: User, expense: Transaction, advance_ids: Sequence[UUID]
) -> None:
    """
    Link advances already received to the credit of `expense`, oldest first:
    each becomes a repayment of it. One the credit can't take whole closes it
    and keeps the rest as its excess (income), as any repayment above its
    credit would; one that finds the credit already closed is refused (422).
    Flushes, doesn't commit.
    """
    if len(set(advance_ids)) != len(advance_ids):
        raise _unprocessable("An advance appears twice")
    if expense.lent_amount is None:
        raise _unprocessable("Only an expense fronted for others can take advances")
    db.flush()  # the expense (new, or with its new lent_amount) must be visible
    advances = (
        db.query(Transaction)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Transaction.id.in_(advance_ids),
            Account.user_id == user.id,
            Transaction.deleted_at.is_(None),
        )
        .order_by(Transaction.date, Transaction.created_at)
        .all()
    )
    if len(advances) != len(advance_ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Advance not found")
    for advance in advances:
        if not advance.awaiting_credit:
            raise _unprocessable(
                f"«{advance.description or 'This income'}» is not an advance waiting for a credit"
            )
        still_open = open_credit_of(db, expense)
        if still_open <= 0:
            raise _unprocessable(
                f"The credit is already closed: «{advance.description or 'the advance'}» "
                "has nothing left to pay back"
            )
        closed = min(advance.amount, still_open)
        # Before the excess: the row may never hold both (CHECK, checked at
        # every flush the queries below trigger).
        advance.awaiting_credit = False
        advance.repayment_excess = validate_repayment_links(
            db,
            user,
            links=[(expense.id, closed)],
            amount=advance.amount,
            currency=advance.currency,
            exclude_id=advance.id,
        )
        set_links(db, advance, [(expense.id, closed)])


def create_offset(
    db: Session,
    user: User,
    *,
    credit_expense_id: UUID,
    account: Account,
    amount: Decimal,
    on_date: date_,
    description: str | None,
    category_id: UUID | None,
    necessity_level_override: str | None,
) -> tuple[Transaction, Transaction]:
    """
    Settle part of a credit in kind and return (spend, repayment). Flushes but
    does not commit — the caller owns the transaction.

    The friend paid for something of the user's own instead of handing cash
    back: the user's share of that is a real spend, and it closes that much
    credit. Nothing moves in cash, so both legs go on one account at the same
    rate and cancel out exactly. The repayment is the usual one (same cap, same
    currency, "Rimborsi", not income); the spend is a plain expense with no
    `lent_amount`.
    """
    expense = validate_repayment(
        db,
        user,
        expense_id=credit_expense_id,
        amount=amount,
        currency=account.currency,
    )
    ensure_account_open_on(account, on_date)

    if category_id is not None:
        spend_category_id = get_owned_leaf_category(db, category_id, user, "expense").id
    else:
        spend_category_id = get_or_create_misc_category(db, user, "expense").id
    repayment_category_id = get_or_create_refunds_category(db, user).id

    # Resolved before the first db.add(): a cache miss must not leave one leg.
    try:
        rate = get_rate(db, account.currency, user.base_currency, on_date)
    except ExchangeRateUnavailable as exc:
        raise _unprocessable(str(exc)) from exc

    label = description or f"Compensazione: {expense.description or 'credito'}"

    def _leg(signed: Decimal, **fields: Any) -> Transaction:
        return Transaction(
            account_id=account.id,
            amount=signed,
            currency=account.currency,
            amount_base_currency=signed * rate,
            exchange_rate=rate,
            date=on_date,
            description=label,
            source="manual",
            **fields,
        )

    spend = _leg(
        -amount,
        type="expense",
        category_id=spend_category_id,
        necessity_level_override=necessity_level_override,
    )
    repayment = _leg(amount, type="income", category_id=repayment_category_id)
    db.add_all([spend, repayment])
    db.flush()  # assigns both ids so they can reference each other

    spend.offset_transaction_id = repayment.id
    repayment.offset_transaction_id = spend.id
    set_links(db, repayment, [(expense.id, amount)])
    return spend, repayment


def ensure_expense_keeps_covering_repayments(
    db: Session,
    expense: Transaction,
    *,
    new_amount: Decimal,
    new_lent_amount: Decimal | None,
) -> None:
    """
    An expense can't be edited into something its repayments contradict: a
    smaller fronted share than what already came back, or none at all, would
    leave repayments pointing at a credit that doesn't exist — 409.
    """
    repaid = repaid_by_expense(db, [expense.id]).get(expense.id, Decimal("0"))
    if (
        new_lent_amount is not None
        and expense.lent_amount is not None
        and new_lent_amount > expense.lent_amount
        and _has_repayment_with_excess(db, expense.id)
    ):
        # An excess is money above a credit that was closed: reopening that
        # credit would leave the excess counted as income while it still had
        # something to close.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A repayment of this expense carries an excess — remove it before "
            "raising the fronted amount",
        )
    if new_lent_amount is None:
        if repaid > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This expense has repayments — delete them before removing "
                "the fronted amount",
            )
        return
    if new_lent_amount > abs(new_amount):
        raise _unprocessable("The amount fronted for others cannot exceed the expense")
    if new_lent_amount < repaid:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"{repaid} has already been paid back — the fronted amount cannot go below it",
        )


def _links_to(db: Session, expense_id: UUID) -> Any:
    """Query over the live links closing `expense_id`, joined to their repayment."""
    repayment, (on, *live) = _live_links()
    return (
        db.query(RepaymentLink)
        .join(repayment, on)
        .filter(RepaymentLink.expense_transaction_id == expense_id, *live)
    ), repayment


def _has_repayment_with_excess(db: Session, expense_id: UUID) -> bool:
    query, repayment = _links_to(db, expense_id)
    return query.filter(repayment.repayment_excess.isnot(None)).first() is not None


def has_live_repayments(db: Session, expense_id: UUID) -> bool:
    query, _ = _links_to(db, expense_id)
    return query.first() is not None


# ---------------------------------------------------------------------------
# Net worth
# ---------------------------------------------------------------------------

@dataclass
class CreditLedger:
    """
    Every fronted amount, every repayment and every advance still waiting for
    its credit, in base currency, so the credits can be read as of any date
    without a query per date (the history chart samples dozens).

    Netted per expense: money that came back before the expense was booked is
    held for the friend until then, a debt, never a credit closed early.
    """

    lent: list[tuple[UUID, date_, Decimal]] = field(default_factory=list)
    repaid: list[tuple[UUID, date_, Decimal]] = field(default_factory=list)
    advances: list[tuple[date_, Decimal]] = field(default_factory=list)

    def split_on(self, on_date: date_) -> tuple[Decimal, Decimal]:
        """(credits, advances held) on `on_date`, both ≥ 0."""
        per_expense: dict[UUID, Decimal] = {}
        for expense_id, day, value in self.lent:
            if day <= on_date:
                per_expense[expense_id] = per_expense.get(expense_id, Decimal("0")) + value
        for expense_id, day, value in self.repaid:
            if day <= on_date:
                per_expense[expense_id] = per_expense.get(expense_id, Decimal("0")) - value
        credits = sum((v for v in per_expense.values() if v > 0), Decimal("0"))
        held = sum((-v for v in per_expense.values() if v < 0), Decimal("0"))
        held += sum((v for day, v in self.advances if day <= on_date), Decimal("0"))
        return credits, held

    def value_on(self, on_date: date_) -> Decimal:
        return self.split_on(on_date)[0]


def load_credit_ledger(db: Session, user: User) -> CreditLedger:
    expense = aliased(Transaction)
    lent_rows = (
        db.query(expense.id, expense.date, expense.lent_amount * expense.exchange_rate)
        .join(Account, Account.id == expense.account_id)
        .filter(
            Account.user_id == user.id,
            Account.deleted_at.is_(None),
            expense.deleted_at.is_(None),
            expense.type == "expense",
            expense.lent_amount.isnot(None),
        )
        .all()
    )
    repaid_rows = (
        db.query(
            expense.id, Transaction.date, RepaymentLink.amount * expense.exchange_rate
        )
        .join(RepaymentLink, RepaymentLink.repayment_transaction_id == Transaction.id)
        .join(expense, expense.id == RepaymentLink.expense_transaction_id)
        .join(Account, Account.id == expense.account_id)
        .filter(
            Account.user_id == user.id,
            Account.deleted_at.is_(None),
            RepaymentLink.deleted_at.is_(None),
            Transaction.deleted_at.is_(None),
            expense.deleted_at.is_(None),
        )
        .all()
    )
    # An advance is valued at its own frozen rate: there is no expense yet.
    advance_rows = (
        db.query(Transaction.date, Transaction.amount_base_currency)
        .join(Account, Account.id == Transaction.account_id)
        .filter(
            Account.user_id == user.id,
            Account.deleted_at.is_(None),
            Transaction.deleted_at.is_(None),
            Transaction.awaiting_credit.is_(True),
        )
        .all()
    )
    return CreditLedger(
        lent=[(row[0], row[1], Decimal(str(row[2]))) for row in lent_rows],
        repaid=[(row[0], row[1], Decimal(str(row[2]))) for row in repaid_rows],
        advances=[(row[0], Decimal(str(row[1]))) for row in advance_rows],
    )
