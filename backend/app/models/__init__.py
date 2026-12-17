"""
SQLAlchemy models for the finance tracker.

Notes:
- Uses SQLAlchemy 2.0 style (Mapped / mapped_column).
- `SoftDeleteMixin` adds `deleted_at`; a default query filter should be applied
  at the repository/service layer (e.g. `.where(Model.deleted_at.is_(None))`)
  rather than relying on callers to remember it every time.
- Money fields use Numeric (maps to Postgres NUMERIC), never Float, and are
  annotated Mapped[Decimal] to match what SQLAlchemy actually hands back.
"""

import calendar
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import ClassVar

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Plain date arithmetic, no models: safe to import from here.
from app.services.periods import next_business_day


class Base(DeclarativeBase):
    pass


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------

class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Display preference (mask every amount in the UI), kept on the account
    # rather than in the browser so it follows the user across devices.
    hide_amounts: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # employee / flat_rate / ordinary; NULL = the "Lavoro" section is off.
    # Only flat_rate unlocks a dedicated section so far. It only gates the
    # UI: a tax liability keeps counting in net worth whatever this says.
    work_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # pending / approved / rejected. Only `approved` can log in or use a
    # token. The default is `approved` so rows that predate the column (the
    # owner's own account) keep working; registration sets it explicitly.
    # Consent given at registration (privacy policy + terms). NULL for accounts
    # that predate the consent checkbox: they were never asked, so nothing is
    # backfilled to look as if they had been.
    terms_accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    terms_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # NULL = the address was never confirmed. Accounts that existed before email
    # verification are stamped on migration: the owner knows them personally.
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_status: Mapped[str] = mapped_column(
        String(10), nullable=False, default="approved", server_default="approved"
    )

    accounts: Mapped[list["Account"]] = relationship(back_populates="user")
    categories: Mapped[list["Category"]] = relationship(back_populates="user")
    budgets: Mapped[list["Budget"]] = relationship(back_populates="user")
    allocation_plans: Mapped[list["AllocationPlan"]] = relationship(back_populates="user")
    savings_goals: Mapped[list["SavingsGoal"]] = relationship(back_populates="user")

    __table_args__ = (
        CheckConstraint(
            "work_type in ('employee','flat_rate','ordinary')", name="ck_users_work_type"
        ),
        CheckConstraint(
            "approval_status in ('pending','approved','rejected')",
            name="ck_users_approval_status",
        ),
    )


# ---------------------------------------------------------------------------
# Currencies (reference table)
# ---------------------------------------------------------------------------

class Currency(Base):
    __tablename__ = "currencies"

    code: Mapped[str] = mapped_column(String(3), primary_key=True)  # e.g. "EUR", "BTC"
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    symbol: Mapped[str] = mapped_column(String(10), nullable=False)
    decimal_places: Mapped[int] = mapped_column(default=2, nullable=False)


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

class Account(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False)  # AccountType enum value
    currency: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)
    # A day, not a timestamp: it is compared against movement dates. Unlike
    # `deleted_at` a closed account stays in balances and history — it just
    # takes no movement dated after it.
    closed_at: Mapped[date | None] = mapped_column(Date, nullable=True)

    user: Mapped["User"] = relationship(back_populates="accounts")
    transactions: Mapped[list["Transaction"]] = relationship(back_populates="account")
    asset_transactions: Mapped[list["AssetTransaction"]] = relationship(back_populates="account")

    __table_args__ = (
        CheckConstraint(
            "type in ('checking','savings','credit_card','investment','crypto_wallet','cash')",
            name="ck_accounts_type",
        ),
    )


# ---------------------------------------------------------------------------
# Categories (self-referential for parent/child)
# ---------------------------------------------------------------------------

class Category(Base, SoftDeleteMixin):
    __tablename__ = "categories"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    type: Mapped[str] = mapped_column(String(10), nullable=False)  # CategoryType enum value
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("categories.id"), nullable=True
    )

    # How essential this kind of spend is, for the planning engine's
    # 50/25/15/10 split. NULL means "not classified yet" and is reported as
    # its own bucket — never silently folded into 'primary', which would
    # inflate the survival budget and the emergency-fund target in a way
    # that looks plausible. Expense categories only.
    # Note this is retroactive by construction: `parent_id` is patchable, so
    # re-parenting a subcategory rewrites past bucket reports through the
    # inheritance chain. (The allocation plan's percentages, by contrast, are
    # versioned by month: see `AllocationPlanVersion`.)
    necessity_level: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Income categories only. CSV import types rows purely by sign (see
    # routers/transactions.py), so refunds, reversals and cashback all land
    # as `income`. Left uncorrected they inflate the denominator of the
    # allocation model and the savings quota with it.
    excluded_from_income_base: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    user: Mapped["User"] = relationship(back_populates="categories")
    parent: Mapped["Category | None"] = relationship(
        remote_side="Category.id", back_populates="children"
    )
    children: Mapped[list["Category"]] = relationship(back_populates="parent")
    transactions: Mapped[list["Transaction"]] = relationship(back_populates="category")
    budgets: Mapped[list["Budget"]] = relationship(back_populates="category")

    __table_args__ = (
        CheckConstraint("type in ('expense','income','transfer')", name="ck_categories_type"),
        CheckConstraint(
            "necessity_level in ('primary','useful','discretionary')",
            name="ck_categories_necessity_level",
        ),
    )


# ---------------------------------------------------------------------------
# Transactions (core table, currency-aware)
# ---------------------------------------------------------------------------

class Transaction(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "transactions"

    id: Mapped[uuid.UUID] = uuid_pk()
    account_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True
    )
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("categories.id"), nullable=True, index=True
    )

    # Original transaction currency/amount, as it happened.
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)

    # Frozen conversion into the user's base currency at the transaction date —
    # never recomputed later, so historical reports stay stable. See exchange_rate.
    amount_base_currency: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)

    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    type: Mapped[str] = mapped_column(String(10), nullable=False)  # TransactionType enum value
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="manual")

    # Per-transaction exception to the category's necessity level — e.g. a
    # "Ristoranti" charge that was actually a work dinner. Wins over both the
    # category's own level and the one inherited from its parent.
    necessity_level_override: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # The other leg of a two-sided giroconto. Read it as "MAY have a
    # counterpart": every opening balance and every portfolio cash leg is a
    # `transfer` with nothing on the other side, so code must never assume
    # a transfer is paired.
    counterpart_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("transactions.id"), nullable=True
    )

    # Expense only: the part of this spend fronted for other people, in the
    # expense's own currency. The spend counts only the rest (see
    # services/credits.py), and what hasn't been paid back yet is a credit
    # that belongs in net worth, never in cash.
    lent_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)

    # LEGACY, read by nothing: a repayment used to point at a single expense
    # here. `RepaymentLink` replaced it (one repayment, several credits); the
    # column stays for the code still running during the deploy window and is
    # dropped by a later migration. Mapped under another name so nobody reaches
    # for it by mistake; every write of a row's links clears it.
    legacy_repays_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        "repays_transaction_id",
        PG_UUID(as_uuid=True),
        ForeignKey("transactions.id"),
        nullable=True,
        index=True,
    )

    # Repayment only: the part of `amount` above the credits it closes (the
    # friend rounded up). It counts as income; the rest is split over the
    # repayment's links. Kept on the same row so the bank's single movement is
    # never split in two.
    repayment_excess: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)

    # Income only: money handed over *ahead* of a spend fronted for others (a
    # friend pays today for next week's dinner). Until it is linked to the
    # expense it is not income and, in net worth, a debt toward the friend;
    # linking it (credits.set_links) clears the flag and it becomes an ordinary
    # repayment dated before its expense.
    awaiting_credit: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    # A return on one of the user's own expenses: stored as an `expense` with a
    # *positive* amount, so every spend aggregate (they all sum signed values)
    # subtracts it in the month it arrives in, in the expense's category, and
    # no income total ever sees it. Netting the original month instead would
    # rewrite a month already closed.
    refunds_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("transactions.id"), nullable=True, index=True
    )

    # The other leg of a credit settled in kind (the friend paid the next dinner
    # instead of handing cash back): an expense for the user's own share and the
    # repayment that closes the credit, on one account, cancelling out in cash.
    # Kept apart from `counterpart_transaction_id` on purpose: a giroconto is
    # listed as one row and mirrors category/description onto its other leg,
    # which would put an expense category on an income.
    offset_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("transactions.id"), nullable=True, index=True
    )

    # Not columns: how much of `lent_amount` has come back, and how much of an
    # expense came back through returns. Set on the instances of a response by
    # services.credits.attach_repaid, None until then.
    repaid_amount: ClassVar[Decimal | None] = None
    refunded_amount: ClassVar[Decimal | None] = None
    # Not a column either: the credits a repayment closes, as
    # {"expense_id", "amount"} dicts, also set by attach_repaid. Empty = not a
    # repayment. A tuple so the class-level default can't be mutated.
    repays: ClassVar[tuple[dict[str, object], ...]] = ()

    account: Mapped["Account"] = relationship(back_populates="transactions")
    category: Mapped["Category | None"] = relationship(back_populates="transactions")
    # View-only: the pair is written by setting the FK columns after both
    # legs have ids. A writable relationship would make the unit of work see
    # two rows that depend on each other and refuse to order the inserts.
    counterpart: Mapped["Transaction | None"] = relationship(
        remote_side="Transaction.id",
        foreign_keys=[counterpart_transaction_id],
        viewonly=True,
    )

    @property
    def counterpart_account_id(self) -> uuid.UUID | None:
        # Lets a list collapse a giroconto into one "A → B" row without
        # shipping the hidden leg.
        return self.counterpart.account_id if self.counterpart is not None else None

    __table_args__ = (
        CheckConstraint("type in ('expense','income','transfer')", name="ck_transactions_type"),
        CheckConstraint("source in ('manual','import')", name="ck_transactions_source"),
        CheckConstraint(
            "necessity_level_override in ('primary','useful','discretionary')",
            name="ck_transactions_necessity_level_override",
        ),
        CheckConstraint(
            "counterpart_transaction_id IS NULL OR counterpart_transaction_id <> id",
            name="ck_transactions_counterpart_not_self",
        ),
        CheckConstraint(
            "lent_amount IS NULL OR "
            "(type = 'expense' AND lent_amount > 0 AND lent_amount <= abs(amount))",
            name="ck_transactions_lent_amount",
        ),
        CheckConstraint(
            "repays_transaction_id IS NULL OR "
            "(type = 'income' AND repays_transaction_id <> id)",
            name="ck_transactions_repays_income_only",
        ),
        CheckConstraint(
            "offset_transaction_id IS NULL OR offset_transaction_id <> id",
            name="ck_transactions_offset_not_self",
        ),
        CheckConstraint(
            "repayment_excess IS NULL OR "
            "(type = 'income' AND repayment_excess > 0 AND repayment_excess < amount)",
            name="ck_transactions_repayment_excess",
        ),
        CheckConstraint(
            "NOT awaiting_credit OR (type = 'income' AND repayment_excess IS NULL "
            "AND refunds_transaction_id IS NULL)",
            name="ck_transactions_awaiting_credit",
        ),
        CheckConstraint(
            "refunds_transaction_id IS NULL OR (type = 'expense' AND amount > 0 "
            "AND refunds_transaction_id <> id AND lent_amount IS NULL)",
            name="ck_transactions_refund",
        ),
    )


class RepaymentLink(Base, TimestampMixin, SoftDeleteMixin):
    """
    One credit closed by a repayment, and by how much. A repayment (an
    `income`) has one link per credit it pays back: a friend settling three
    dinners at once makes one bank movement, kept as one row. The links' sum is
    the repayment's `amount` minus its `repayment_excess`.

    A repayment's links live and die with it: deleting the repayment or
    re-pointing it soft-deletes them (so retention purges them alongside),
    and every query also checks the repayment row itself.
    """

    __tablename__ = "repayment_links"

    id: Mapped[uuid.UUID] = uuid_pk()
    repayment_transaction_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("transactions.id"), nullable=False, index=True
    )
    expense_transaction_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("transactions.id"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_repayment_links_amount"),
        CheckConstraint(
            "repayment_transaction_id <> expense_transaction_id",
            name="ck_repayment_links_not_self",
        ),
        Index(
            "uq_repayment_links_live_pair",
            "repayment_transaction_id",
            "expense_transaction_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------

class Budget(Base, SoftDeleteMixin):
    __tablename__ = "budgets"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("categories.id"), nullable=False
    )
    period: Mapped[str] = mapped_column(String(10), nullable=False)  # BudgetPeriod enum value
    amount_limit: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)

    user: Mapped["User"] = relationship(back_populates="budgets")
    category: Mapped["Category"] = relationship(back_populates="budgets")

    __table_args__ = (
        CheckConstraint("period in ('monthly','yearly')", name="ck_budgets_period"),
    )


# ---------------------------------------------------------------------------
# Allocation plan (planning engine — how income should be split)
# ---------------------------------------------------------------------------

class AllocationPlan(Base, TimestampMixin, SoftDeleteMixin):
    """
    The user's income-split model, preset to 50/25/15/10.

    One live plan per user, but deliberately with NO unique index on
    `user_id`: the plan is get-or-created on first read, and a unique index
    would turn two concurrent first reads into an IntegrityError surfacing
    as a generic 500. The "Varie" category get-or-create works precisely
    because a duplicate row is harmless. Callers take the oldest surviving
    row, which is deterministic whether or not a race ever happened.

    The row is the plan *now*. Editing the percentages changes how the
    current month reads, and every month after it, but not the months
    before: each change is also written to `allocation_plan_versions`, valid
    from the month it was made in, and a past month reads the percentages it
    had (`planning.plan_versions`). It used to rewrite every past month, so a
    year of plan-vs-actual changed meaning with one edit. The other settings
    (lookback, operating-cash months, source account) only steer what is
    computed today and stay unversioned.
    """

    __tablename__ = "allocation_plans"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )

    pct_primary: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    pct_useful: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    pct_discretionary: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    pct_savings: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)

    # How many complete months the primary-expense average looks back over.
    # Feeds both the survival budget and phase C's dynamic emergency-fund
    # target, so it is a plan-level setting rather than a query parameter.
    lookback_months: Mapped[int] = mapped_column(
        Integer, nullable=False, default=6, server_default="6"
    )

    # Pillar 1 (operating cash): how many months of average total spend the
    # accounts no goal or provision claims should hold. Below it, the
    # pillars view says the current accounts are running thin.
    operating_cash_months: Mapped[Decimal] = mapped_column(
        Numeric(4, 1), nullable=False, default=Decimal("1"), server_default="1"
    )

    # The account income lands on — the source leg of any suggested
    # transfer. Without it the waterfall can only advise, not propose an
    # executable giroconto.
    default_source_account_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=True
    )

    user: Mapped["User"] = relationship(back_populates="allocation_plans")

    __table_args__ = (
        CheckConstraint(
            "pct_primary + pct_useful + pct_discretionary + pct_savings = 100",
            name="ck_allocation_plans_percentages_sum",
        ),
        CheckConstraint("lookback_months between 1 and 60", name="ck_allocation_plans_lookback"),
    )


class AllocationPlanVersion(Base, TimestampMixin):
    """
    The four percentages as they were from `valid_from` (a month's first
    day) until the next version. Written only when they change: a user who
    never edits the plan has none, and the live plan then applies to every
    month. The first edit also writes what applied until then, from
    `HISTORY_START`, so the months before keep it.

    Per user, not per plan row: `allocation_plans` may hold a harmless
    duplicate (see above) and the history must not split across them. One
    row per month (unique, written with ON CONFLICT): a second edit in the
    same month replaces the first. No soft delete: a version is never
    retired, only superseded.
    """

    __tablename__ = "allocation_plan_versions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    pct_primary: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    pct_useful: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    pct_discretionary: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    pct_savings: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "pct_primary + pct_useful + pct_discretionary + pct_savings = 100",
            name="ck_allocation_plan_versions_percentages_sum",
        ),
        CheckConstraint(
            "extract(day from valid_from) = 1", name="ck_allocation_plan_versions_month_start"
        ),
        UniqueConstraint("user_id", "valid_from", name="uq_allocation_plan_versions_month"),
    )


# ---------------------------------------------------------------------------
# Savings goals (planning engine — the rungs of the waterfall)
# ---------------------------------------------------------------------------

class SavingsGoal(Base, TimestampMixin, SoftDeleteMixin):
    """
    One rung of the savings ladder. The savings quota fills rungs in
    `priority` order and only spills into the next once the one above is
    full, which is what makes the emergency fund refill itself: drain it
    and its gap reopens, putting it back at the top with no special case.

    There is deliberately no unique index on (user_id, priority) — see the
    migration for why swapping two priorities could never satisfy one.
    Ordering is (priority, created_at), deterministic even on a tie.
    """

    __tablename__ = "savings_goals"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)

    target_mode: Mapped[str] = mapped_column(String(30), nullable=False)
    # `months_of_primary_expenses` only: the multiplier on average monthly
    # primary spend (4 / 8 / 12 or anything else). Makes the target move
    # with the user's actual cost of living instead of a fixed number that
    # silently goes stale.
    target_months: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    # `fixed_amount` only.
    target_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    # A medium-term, fixed-amount goal can be due on a date ("10k for the car
    # in a year"): it then reports the monthly rate it needs and the date the
    # quota actually reaches it. The cascade still runs on `priority`; a new
    # dated goal is only *placed* by its date (see the router).
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Reached and spent. Unlike a drained emergency fund, whose reopened gap
    # is the point, buying the car must close the goal, not ask for 10k
    # again. Completing retires the sources, freeing the accounts.
    completed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Long-term only: a piano di accumulo. Its products are sources with an
    # amount and a day of the month; the cascade asks their sum each month,
    # less what was already put in, and goes on to the next rung instead of
    # absorbing the rest — so several PACs can sit in pillar 4 beside the one
    # open-ended "residual" goal. A PAC without products asks nothing.
    pac: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    user: Mapped["User"] = relationship(back_populates="savings_goals")
    sources: Mapped[list["SavingsGoalSource"]] = relationship(back_populates="goal")

    def contribution_in(self, year: int, month: int) -> Decimal | None:
        """
        A PAC's monthly amount in a month: the sum of its products active
        that month (not paused, not added after their day). Never stored, so
        it can't drift from them. None for any other goal.
        """
        if not self.pac:
            return None
        return sum(
            (
                s.monthly_amount
                for s in self.sources
                if s.deleted_at is None
                and s.monthly_amount is not None
                and s.is_active_in(year, month)
            ),
            Decimal("0"),
        )

    @property
    def monthly_contribution(self) -> Decimal | None:
        """This month's: what the goal's API shape reports."""
        today = date.today()
        return self.contribution_in(today.year, today.month)

    __table_args__ = (
        CheckConstraint(
            "kind in ('emergency_fund','medium_term','long_term')",
            name="ck_savings_goals_kind",
        ),
        CheckConstraint(
            "target_mode in ('months_of_primary_expenses','fixed_amount','open_ended')",
            name="ck_savings_goals_target_mode",
        ),
        CheckConstraint(
            "(target_mode = 'months_of_primary_expenses'"
            "  AND target_months IS NOT NULL AND target_amount IS NULL)"
            " OR (target_mode = 'fixed_amount'"
            "  AND target_amount IS NOT NULL AND target_months IS NULL)"
            " OR (target_mode = 'open_ended'"
            "  AND target_months IS NULL AND target_amount IS NULL)",
            name="ck_savings_goals_target_parameters",
        ),
        CheckConstraint("priority >= 0", name="ck_savings_goals_priority"),
        CheckConstraint(
            "target_date IS NULL OR (kind = 'medium_term' AND target_mode = 'fixed_amount')",
            name="ck_savings_goals_target_date",
        ),
        CheckConstraint("NOT pac OR kind = 'long_term'", name="ck_savings_goals_pac"),
    )


class SavingsGoalSource(Base, TimestampMixin, SoftDeleteMixin):
    """
    What counts toward a goal: `(account)` = the account's cash,
    `(account, asset)` = that holding inside it — the grain of
    `FlatRateProvisionSource`. A broker's uninvested cash and its ETF are two
    rows, and may fund two different goals.

    A holding is valued from the caches only (`net_worth.cached_holding_values`:
    the latest stored price and rate, never a fetch), so a GET of the
    waterfall still makes no external request. That is the reason sources
    used to be accounts only.

    Each source funds at most one goal, or its value would be counted twice
    over. That rule's scope is the user rather than the goal, so it can't be
    a unique index here and lives in the router as a 409.
    """

    __tablename__ = "savings_goal_sources"

    id: Mapped[uuid.UUID] = uuid_pk()
    goal_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("savings_goals.id"), nullable=False, index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id"), nullable=True
    )
    # A PAC's product: what to buy each month (base currency) and on which
    # day (29–31 = the month's last day; a holiday moves it to the next
    # working day, as brokers do). Holdings only — cash is where the
    # giroconto lands, not something to buy — and only on a PAC goal
    # (router). A product may not be held yet: a PAC starts before its
    # first purchase.
    monthly_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    purchase_day: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    # A product on pause (a rebalance, a lean month): from `paused_since`
    # until `resume_on` (excluded), or open-ended. Dates rather than a flag
    # so a past month still reads as it was, and a pause can end by itself.
    paused_since: Mapped[date | None] = mapped_column(Date, nullable=True)
    resume_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "(monthly_amount IS NULL AND purchase_day IS NULL)"
            " OR (asset_id IS NOT NULL AND monthly_amount > 0"
            " AND purchase_day BETWEEN 1 AND 31)",
            name="ck_savings_goal_sources_pac_product",
        ),
        CheckConstraint(
            "(paused_since IS NULL AND resume_on IS NULL)"
            " OR (monthly_amount IS NOT NULL AND paused_since IS NOT NULL"
            " AND (resume_on IS NULL OR resume_on > paused_since))",
            name="ck_savings_goal_sources_pause",
        ),
    )

    def planned_day(self, year: int, month: int) -> date:
        """
        The purchase in a month: the day (29–31 = the last day when shorter),
        moved to the next working day as a broker executes it.
        """
        last = calendar.monthrange(year, month)[1]
        return next_business_day(date(year, month, min(self.purchase_day or 1, last)))

    def is_paused_in(self, year: int, month: int) -> bool:
        """
        Paused that month: the pause starts by the month's end, even after
        its purchase day ("stop it" means this month too, if not bought
        yet), and doesn't end by that day (resumed on or before it, the month
        is bought as usual).
        """
        if self.paused_since is None or self.purchase_day is None:
            return False
        last = date(year, month, calendar.monthrange(year, month)[1])
        day = self.planned_day(year, month)
        return self.paused_since <= last and (self.resume_on is None or self.resume_on > day)

    def is_active_in(self, year: int, month: int) -> bool:
        """Asks its amount that month: not paused, and not added after its
        day (it starts the month after)."""
        if self.is_paused_in(year, month):
            return False
        added = self.created_at.date() if self.created_at else None
        return added is None or added <= self.planned_day(year, month)

    goal: Mapped["SavingsGoal"] = relationship(back_populates="sources")
    account: Mapped["Account"] = relationship()
    asset: Mapped["Asset | None"] = relationship()


class SavingsAllocation(Base, TimestampMixin, SoftDeleteMixin):
    """
    A giroconto executed against a savings goal, for one period.

    Its only job is to answer "how much of this period's savings quota is
    already spoken for". Without it, reloading the waterfall after acting
    on it would offer the same money again, and a user following the
    suggestions twice would double-transfer.

    `transaction_id` points at the destination leg. Deleting that leg
    soft-deletes this row as well — otherwise a cancelled giroconto would
    keep consuming quota that was never actually moved.
    """

    __tablename__ = "savings_allocations"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    goal_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("savings_goals.id"), nullable=False, index=True
    )
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("transactions.id"), nullable=False, index=True
    )
    # Always the canonical month start from services/periods.py — a second
    # definition of "which month" would make this lookup silently miss.
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount_base_currency: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)

    goal: Mapped["SavingsGoal"] = relationship()
    transaction: Mapped["Transaction"] = relationship()


# ---------------------------------------------------------------------------
# Assets / Asset transactions / Prices (phase 3 — portfolio tracker)
# ---------------------------------------------------------------------------

class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[uuid.UUID] = uuid_pk()
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(10), nullable=False)  # stock/etf/crypto/metal
    currency: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"), nullable=False)

    asset_transactions: Mapped[list["AssetTransaction"]] = relationship(back_populates="asset")
    prices: Mapped[list["AssetPrice"]] = relationship(back_populates="asset")

    __table_args__ = (
        UniqueConstraint("symbol", "asset_type", name="uq_assets_symbol_type"),
        # 'metal' rows are seeded by migration (GC=F, SI=F, PL=F) and only
        # price physical_assets — they are never bought through the portfolio.
        CheckConstraint(
            "asset_type in ('stock','etf','crypto','metal')", name="ck_assets_type"
        ),
    )


class AssetPrice(Base):
    __tablename__ = "asset_prices"

    id: Mapped[uuid.UUID] = uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("assets.id"), nullable=False, index=True
    )
    price: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)

    asset: Mapped["Asset"] = relationship(back_populates="prices")

    __table_args__ = (
        UniqueConstraint("asset_id", "date", name="uq_asset_prices_asset_date"),
    )


# ---------------------------------------------------------------------------
# Exchange rates
# ---------------------------------------------------------------------------

class ExchangeRate(Base):
    __tablename__ = "exchange_rates"

    id: Mapped[uuid.UUID] = uuid_pk()
    from_currency: Mapped[str] = mapped_column(
        String(3), ForeignKey("currencies.code"), nullable=False
    )
    to_currency: Mapped[str] = mapped_column(
        String(3), ForeignKey("currencies.code"), nullable=False
    )
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "from_currency", "to_currency", "date", name="uq_exchange_rates_pair_date"
        ),
    )

from app.models.asset_transaction import AssetTransaction  # noqa: F401,E402
from app.models.flat_rate import (  # noqa: F401,E402
    FlatRateProvisionSource,
    FlatRateSettings,
    FlatRateYear,
    Invoice,
    TaxPayment,
)
from app.models.physical_asset import (  # noqa: F401,E402
    PhysicalAsset,
    PhysicalAssetMovement,
    PhysicalAssetValuation,
    VehicleDeadline,
)
from app.models.portfolio_allocation import (  # noqa: F401,E402
    AssetExposure,
    AssetProfile,
    PortfolioRule,
)
from app.models.refresh_token import RefreshToken  # noqa: F401,E402
