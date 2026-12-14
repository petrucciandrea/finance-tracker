"""
A piano di accumulo's products, month by month: was each one bought?

The cascade moves the money (the giroconto to the broker); this module looks
at the other half, the purchase, from the portfolio's own buys. Computed on
read like the alerts: a PAC created mid-month, or a buy imported from a CSV
days later, reads right at the next visit, with no check run once and
remembered.

- Due date: the product's day in the month (29–31 = the last day when the
  month is shorter), moved to the next working day as brokers do.
- Done: bought at least `DONE_SHARE` of the amount, in base currency. Whole
  shares, price moves and fees never make a purchase exact.
- Late: `GRACE_DAYS` past the due date with nothing bought: enough for the
  order to settle and the statement to be imported.
- A product added after this month's day starts next month, unless it was
  bought already. A missed month isn't carried over: a PAC is a habit, not a
  debt.
- A product paused that month (the pause starts by the month's end and
  doesn't end by its day) asks nothing and is never late; bought anyway, it
  still reads as bought.
"""

import calendar
from collections import defaultdict
from datetime import date as date_
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.models import Account, AssetPrice, AssetTransaction, SavingsGoal, User
from app.schemas import PacProduct, PacProductStatus
from app.services.periods import month_start, next_business_day

DONE_SHARE = Decimal("0.9")
GRACE_DAYS = 3


def products(goal: SavingsGoal) -> list:
    """The goal's PAC products: its live sources with a plan."""
    return [
        s for s in goal.sources if s.deleted_at is None and s.monthly_amount is not None
    ]


def due_date(year: int, month: int, day: int) -> date_:
    last = calendar.monthrange(year, month)[1]
    return next_business_day(date_(year, month, min(day, last)))



def _bought(
    db: Session, user: User, keys: set[tuple[UUID, UUID]], start: date_, end: date_
) -> dict[tuple[UUID, UUID], Decimal]:
    if not keys:
        return {}
    rows = (
        db.query(
            AssetTransaction.account_id,
            AssetTransaction.asset_id,
            func.sum(AssetTransaction.amount_base_currency).label("total"),
        )
        .join(Account, Account.id == AssetTransaction.account_id)
        .filter(
            Account.user_id == user.id,
            AssetTransaction.deleted_at.is_(None),
            AssetTransaction.type == "buy",
            AssetTransaction.date >= start,
            AssetTransaction.date <= end,
            AssetTransaction.account_id.in_({a for a, _ in keys}),
        )
        .group_by(AssetTransaction.account_id, AssetTransaction.asset_id)
        .all()
    )
    totals: dict[tuple[UUID, UUID], Decimal] = defaultdict(lambda: Decimal("0"))
    for row in rows:
        m = row._mapping
        totals[(m["account_id"], m["asset_id"])] = abs(Decimal(m["total"]))
    return totals


def _latest_prices(db: Session, asset_ids: set[UUID]) -> dict[UUID, tuple[Decimal, date_]]:
    """
    The latest cached quote per product, never a fetch: it prefills the
    purchase form, where the user types the price actually paid anyway.
    """
    if not asset_ids:
        return {}
    latest = (
        db.query(AssetPrice.asset_id, func.max(AssetPrice.date).label("day"))
        .filter(AssetPrice.asset_id.in_(asset_ids))
        .group_by(AssetPrice.asset_id)
        .subquery()
    )
    rows = (
        db.query(AssetPrice.asset_id, AssetPrice.price, AssetPrice.date)
        .join(
            latest,
            (latest.c.asset_id == AssetPrice.asset_id) & (latest.c.day == AssetPrice.date),
        )
        .all()
    )
    return {r._mapping["asset_id"]: (r._mapping["price"], r._mapping["date"]) for r in rows}


def month_status(
    db: Session, user: User, goals: list[SavingsGoal], on_date: date_, today: date_ | None = None
) -> dict[UUID, list[PacProduct]]:
    """Per PAC goal, its products' purchase in the month containing `on_date`."""
    today = today or date_.today()
    start = month_start(on_date)
    end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    # A past month is judged as a whole; the current one as of today.
    as_of = min(today, end)

    plans = {g.id: products(g) for g in goals if g.pac}
    keys = {(s.account_id, s.asset_id) for items in plans.values() for s in items}
    bought = _bought(db, user, keys, start, end)
    prices = _latest_prices(db, {asset_id for _, asset_id in keys})

    result: dict[UUID, list[PacProduct]] = {}
    for goal_id, items in plans.items():
        rows: list[PacProduct] = []
        for source in items:
            amount = Decimal(source.monthly_amount)
            due = source.planned_day(start.year, start.month)
            spent = bought.get((source.account_id, source.asset_id), Decimal("0"))
            added_on = source.created_at.date() if source.created_at else start
            if spent >= amount * DONE_SHARE:
                status = PacProductStatus.done
            elif source.is_paused_in(start.year, start.month):
                status = PacProductStatus.paused
            elif spent > 0:
                status = PacProductStatus.partial
            elif added_on > due:
                # The same test as the goal's contribution, so a product the
                # row says starts next month isn't in this month's amount.
                status = PacProductStatus.next_month
            elif as_of > due + timedelta(days=GRACE_DAYS):
                status = PacProductStatus.late
            else:
                status = PacProductStatus.scheduled
            rows.append(
                PacProduct(
                    source_id=source.id,
                    account_id=source.account_id,
                    account_name=source.account.name,
                    asset_id=source.asset_id,
                    symbol=source.asset.symbol,
                    name=source.asset.name,
                    monthly_amount=amount,
                    purchase_day=source.purchase_day,
                    paused_since=source.paused_since,
                    resume_on=source.resume_on,
                    due_date=due,
                    bought_amount=spent.quantize(Decimal("0.01")),
                    status=status,
                    asset_type=source.asset.asset_type,
                    asset_currency=source.asset.currency,
                    last_price=prices.get(source.asset_id, (None, None))[0],
                    last_price_date=prices.get(source.asset_id, (None, None))[1],
                )
            )
        rows.sort(key=lambda r: (r.due_date, r.symbol))
        result[goal_id] = rows
    return result


UPCOMING_DAYS = 7


def upcoming_purchases(
    db: Session, user: User, today: date_
) -> list[tuple[UUID, str, date_, Decimal]]:
    """
    Purchases due within `UPCOMING_DAYS` and not made yet, as commitments of
    the broker account (account, label, due date, amount still to buy): the
    alerts then say when its cash won't cover them, before the day rather
    than after. Only where the account is in the base currency, the
    currency of the amounts: converting would need a live rate on a GET.
    """
    goals = (
        db.query(SavingsGoal)
        .options(selectinload(SavingsGoal.sources))
        .filter(
            SavingsGoal.user_id == user.id,
            SavingsGoal.deleted_at.is_(None),
            SavingsGoal.completed_at.is_(None),
            SavingsGoal.pac.is_(True),
        )
        .all()
    )
    horizon = today + timedelta(days=UPCOMING_DAYS)
    result: list[tuple[UUID, str, date_, Decimal]] = []
    for goal_id, rows in month_status(db, user, goals, today, today).items():
        for row in rows:
            account = next(
                s.account for g in goals if g.id == goal_id for s in g.sources
                if s.id == row.source_id
            )
            if (
                row.status != PacProductStatus.scheduled
                or not today <= row.due_date <= horizon
                or account.currency != user.base_currency
            ):
                continue
            result.append(
                (row.account_id, f"PAC · {row.symbol}", row.due_date,
                 row.monthly_amount - row.bought_amount)
            )
    return result
