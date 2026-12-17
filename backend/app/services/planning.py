"""
The allocation model (50/25/15/10), the survival budget, and the
what-if simulator.

Four decisions worth knowing before reading the code:

- **The income base is the period's real income, net of P.IVA taxes**,
  not a declared salary, so every figure here moves with what actually
  landed in the accounts. `necessity.income_total` already clamps it at zero
  and drops categories opted out of the base; `necessity.flat_rate_taxes`
  takes off what the F24s will ask on each invoice collected (imposta, INPS,
  a first year's advances, the bollo), in the month of the collection. The
  F24 payments are then left out of the spend, or every tax would count
  twice. It was gross once, with the taxes as spend in the F24's month: a
  month of invoices read as savings that were the State's, June and
  November read as losses, and the F24s inflated every spend average, the
  emergency fund's target included, for money the provision already held.

- **A past month reads the plan it had.** The percentages are versioned by
  month (`allocation_plan_versions`, written by `record_percentages`): an edit
  applies from the month it is made in, and a range spanning a change takes
  each part's own percentages (`plan_segments`).

- **Unclassified spend is never folded into a bucket.** It is reported
  alongside a coverage percentage, because a plan computed over half-
  classified data is not wrong so much as unknowable, and saying so is
  more useful than a confident wrong number.

- **An unknown average is None, never zero.** This is the sharpest edge in
  the module: a brand-new user has no complete month of history, and zero
  would mean "you need nothing to live on" — which in phase C also marks a
  dynamic emergency-fund target as already met, releasing the whole savings
  quota to the next goal down the ladder.
"""

from dataclasses import dataclass
from datetime import date as date_
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Account, AllocationPlan, AllocationPlanVersion, Transaction, User
from app.schemas import (
    AllocationBucket,
    AllocationBucketStatus,
    AllocationStatus,
    IncomeCategoryBreakdown,
    SavingsGoalKind,
    SimulatedBucket,
    SimulationRequest,
    SimulationResponse,
    SurvivalBudget,
)
from app.services.necessity import (
    UNCLASSIFIED,
    classification_coverage,
    flat_rate_taxes,
    income_by_category,
    income_total,
    spend_by_necessity,
    spend_by_necessity_and_category,
)
from app.services.periods import add_months, month_start, months_between, period_bounds

# The preset the requirement names. Stored per user on first read rather
# than hardcoded at read time, so changing it later doesn't silently
# rewrite every existing user's plan.
DEFAULT_PERCENTAGES = {
    "pct_primary": Decimal("50"),
    "pct_useful": Decimal("25"),
    "pct_discretionary": Decimal("15"),
    "pct_savings": Decimal("10"),
}
DEFAULT_LOOKBACK_MONTHS = 6

# The three spend buckets, in the order they are reported.
SPEND_BUCKETS = (
    AllocationBucket.primary,
    AllocationBucket.useful,
    AllocationBucket.discretionary,
)

_PERCENTAGE_FIELD = {
    AllocationBucket.primary: "pct_primary",
    AllocationBucket.useful: "pct_useful",
    AllocationBucket.discretionary: "pct_discretionary",
    AllocationBucket.savings: "pct_savings",
}


@dataclass(frozen=True)
class IncomeBase:
    gross: Decimal
    # P.IVA taxes on the invoices collected in the period (an estimate, see
    # `necessity.flat_rate_taxes`). Zero for everyone else: a salary lands net.
    taxes: Decimal

    @property
    def net(self) -> Decimal:
        # Clamped like the gross: a negative base would invert the quota.
        return max(Decimal("0"), self.gross - self.taxes)


def income_components(
    db: Session, user: User, *, date_from: date_, date_to: date_
) -> IncomeBase:
    return IncomeBase(
        gross=income_total(db, user, date_from=date_from, date_to=date_to),
        taxes=flat_rate_taxes(db, user, date_from=date_from, date_to=date_to),
    )


def income_base(db: Session, user: User, *, date_from: date_, date_to: date_) -> Decimal:
    """
    The allocation model's denominator: the period's income net of P.IVA
    taxes. The F24 that pays them is not spend (`necessity.is_tax_payment`).
    """
    return income_components(db, user, date_from=date_from, date_to=date_to).net


def get_or_create_plan(db: Session, user: User) -> AllocationPlan:
    """
    The user's live plan, created with the preset on first read.

    Takes the oldest surviving row rather than asserting there is exactly
    one: there is no unique index on `user_id` (see the model for why), so
    a concurrent first read can leave a duplicate. Ordering makes the
    choice deterministic whether or not that ever happens.
    """
    plan = (
        db.query(AllocationPlan)
        .filter(AllocationPlan.user_id == user.id, AllocationPlan.deleted_at.is_(None))
        .order_by(AllocationPlan.created_at, AllocationPlan.id)
        .first()
    )
    if plan is not None:
        return plan

    plan = AllocationPlan(
        user_id=user.id, lookback_months=DEFAULT_LOOKBACK_MONTHS, **DEFAULT_PERCENTAGES
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return plan


PERCENTAGE_FIELDS = tuple(_PERCENTAGE_FIELD.values())

# `valid_from` of the version that freezes what applied before the first edit:
# a month earlier than any movement, so every past month finds a version.
HISTORY_START = date_(1900, 1, 1)

Percentages = dict[AllocationBucket, Decimal]


def _percentages(row: AllocationPlan | AllocationPlanVersion) -> Percentages:
    return {
        bucket: Decimal(str(getattr(row, field))) for bucket, field in _PERCENTAGE_FIELD.items()
    }


def plan_versions(db: Session, user: User) -> list[AllocationPlanVersion]:
    """Every version, oldest first. A handful of rows: one per edited month."""
    return (
        db.query(AllocationPlanVersion)
        .filter(AllocationPlanVersion.user_id == user.id)
        .order_by(AllocationPlanVersion.valid_from)
        .all()
    )


def _percentages_on(
    versions: list[AllocationPlanVersion], plan: AllocationPlan, day: date_
) -> Percentages:
    """
    The percentages in force on `day`: the latest version from on or before
    it. No version at all = the plan was never edited, and the live row is
    what every month had.
    """
    chosen = None
    for version in versions:
        if version.valid_from <= day:
            chosen = version
    if chosen is None:
        # Before the first version (it starts at HISTORY_START, so only a row
        # written some other way): its values are the oldest known.
        chosen = versions[0] if versions else None
    return _percentages(chosen if chosen is not None else plan)


def percentages_on(db: Session, user: User, plan: AllocationPlan, day: date_) -> Percentages:
    return _percentages_on(plan_versions(db, user), plan, day)


def plan_segments(
    db: Session, user: User, plan: AllocationPlan, start: date_, end: date_
) -> list[tuple[date_, date_, Percentages]]:
    """
    The inclusive range cut where the percentages change, each part with its
    own. One part for a month (versions start on a month's first day).
    """
    versions = plan_versions(db, user)
    cuts = sorted({v.valid_from for v in versions if start < v.valid_from <= end})
    starts = [start, *cuts]
    segments = []
    for index, segment_start in enumerate(starts):
        segment_end = cuts[index] - timedelta(days=1) if index < len(cuts) else end
        percentages = _percentages_on(versions, plan, segment_start)
        segments.append((segment_start, segment_end, percentages))
    return segments


def record_percentages(
    db: Session, user: User, plan: AllocationPlan, new: dict[str, Decimal], today: date_
) -> None:
    """
    Store a change of the four percentages, valid from `today`'s month; the
    caller then updates the live row and commits. On the first change the
    percentages until now are written too, from `HISTORY_START`: without a
    version they were what every month read, and must stay so for the past.

    Upserts (`ON CONFLICT`): a second edit in the same month replaces the
    first, and two concurrent edits can't collide on the unique month.
    """
    def upsert(valid_from: date_, values: dict[str, Decimal], *, replace: bool) -> None:
        statement = pg_insert(AllocationPlanVersion).values(
            user_id=user.id, valid_from=valid_from, **values
        )
        keys = ["user_id", "valid_from"]
        if replace:
            statement = statement.on_conflict_do_update(index_elements=keys, set_=values)
        else:
            statement = statement.on_conflict_do_nothing(index_elements=keys)
        db.execute(statement)

    current = {field: getattr(plan, field) for field in PERCENTAGE_FIELDS}
    upsert(HISTORY_START, current, replace=False)
    upsert(month_start(today), new, replace=True)


def _quantize_money(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"))


def allocation_status(db: Session, user: User, on_date: date_) -> AllocationStatus:
    """Planned split vs what actually happened, for the month containing on_date."""
    period_start, period_end = period_bounds("monthly", on_date)
    return allocation_between(db, user, period_start, period_end)


def allocation_between(
    db: Session, user: User, period_start: date_, period_end: date_
) -> AllocationStatus:
    """
    The same split over any inclusive range: the summary report reads a whole
    year with it. Each month is measured against the percentages it had: a
    range spanning a change of plan adds up each part's targets, and reports
    the resulting share of the income as the bucket's percentage.
    """
    plan = get_or_create_plan(db, user)
    segments = plan_segments(db, user, plan, period_start, period_end)

    gross = taxes = income = Decimal("0")
    targets = {bucket: Decimal("0") for bucket in AllocationBucket}
    for segment_start, segment_end, percentages in segments:
        components = income_components(db, user, date_from=segment_start, date_to=segment_end)
        gross += components.gross
        taxes += components.taxes
        income += components.net
        for bucket in AllocationBucket:
            targets[bucket] += components.net * percentages[bucket] / Decimal("100")
    latest = segments[-1][2]

    def percentage(bucket: AllocationBucket) -> Decimal:
        if len(segments) == 1 or income == 0:
            return latest[bucket]
        return (targets[bucket] / income * 100).quantize(Decimal("0.01"))

    buckets = spend_by_necessity(db, user, date_from=period_start, date_to=period_end)

    unclassified = buckets.get(UNCLASSIFIED, Decimal("0"))
    total_spend = sum(buckets.values(), Decimal("0"))

    statuses: list[AllocationBucketStatus] = []
    for bucket in SPEND_BUCKETS:
        statuses.append(
            _bucket_status(
                bucket,
                percentage=percentage(bucket),
                target=targets[bucket],
                actual=buckets.get(bucket.value, Decimal("0")),
            )
        )

    # Savings is the residual: what income was left after every expense,
    # unclassified included. Deriving it from spend rather than from
    # transfers into savings accounts keeps it honest — money not spent is
    # saved whether or not it has been moved yet.
    statuses.append(
        _bucket_status(
            AllocationBucket.savings,
            percentage=percentage(AllocationBucket.savings),
            target=targets[AllocationBucket.savings],
            actual=income - total_spend,
        )
    )

    return AllocationStatus(
        base_currency=user.base_currency,
        period_start=period_start,
        period_end=period_end,
        income_total=_quantize_money(income),
        income_gross=_quantize_money(gross),
        income_taxes=_quantize_money(taxes),
        buckets=statuses,
        unclassified_amount=_quantize_money(unclassified),
        classification_coverage=classification_coverage(buckets),
        income_breakdown=[
            IncomeCategoryBreakdown(
                category_id=row["category_id"],
                category_name=row["category_name"],
                excluded_from_income_base=row["excluded_from_income_base"],
                total_amount_base_currency=_quantize_money(
                    row["total_amount_base_currency"]
                ),
            )
            for row in income_by_category(
                db, user, date_from=period_start, date_to=period_end
            )
        ],
    )


def _bucket_status(
    bucket: AllocationBucket,
    *,
    percentage: Decimal,
    target: Decimal,
    actual: Decimal,
) -> AllocationBucketStatus:
    percentage_used = float(actual / target * 100) if target else 0.0
    return AllocationBucketStatus(
        bucket=bucket,
        percentage=percentage,
        target_amount=_quantize_money(target),
        actual_amount=_quantize_money(actual),
        deviation=_quantize_money(target - actual),
        percentage_used=round(percentage_used, 1),
        is_over_target=actual > target,
    )


def _first_transaction_date(db: Session, user: User) -> date_ | None:
    return (
        db.query(func.min(Transaction.date))
        .join(Account, Account.id == Transaction.account_id)
        .filter(Account.user_id == user.id, Transaction.deleted_at.is_(None))
        .scalar()
    )


def _analysis_window(
    db: Session, user: User, *, as_of: date_, lookback_months: int
) -> tuple[date_, date_, int] | None:
    """
    The complete months the averages are computed over, as
    `(start, end, month_count)`.

    The window ends with the month *before* the one containing `as_of`: a
    month still in progress would drag every average down simply by not
    having finished yet.

    It starts at the later of the lookback window and the user's first
    transaction, and counts only whole months in between. Counting "months
    since the first transaction" instead would give full weight to a first
    month that began on the 25th. Returns None when that leaves nothing —
    which is the signal callers turn into "unavailable", never into zero.
    """
    window_end = add_months(month_start(as_of), -1)
    window_start = add_months(window_end, -(lookback_months - 1))

    first_transaction = _first_transaction_date(db, user)
    if first_transaction is None:
        return None

    effective_start = max(window_start, month_start(first_transaction))
    if effective_start > window_end:
        return None

    month_count = months_between(effective_start, window_end) + 1
    _, end_of_window = period_bounds("monthly", window_end)
    return effective_start, end_of_window, month_count


def average_monthly_primary_expenses(
    db: Session, user: User, *, as_of: date_, lookback_months: int
) -> Decimal | None:
    """
    Mean monthly spend on primary-necessity categories — the survival
    budget, and the multiplier behind phase C's dynamic emergency-fund
    target. None when there is no complete month to average.
    """
    window = _analysis_window(db, user, as_of=as_of, lookback_months=lookback_months)
    if window is None:
        return None

    start, end, month_count = window
    buckets = spend_by_necessity(db, user, date_from=start, date_to=end)
    primary = buckets.get(AllocationBucket.primary.value, Decimal("0"))
    return _quantize_money(primary / month_count)


def average_monthly_total_expenses(
    db: Session, user: User, *, as_of: date_, lookback_months: int
) -> Decimal | None:
    """Mean monthly spend, every necessity level and the unclassified. None = unknown."""
    window = _analysis_window(db, user, as_of=as_of, lookback_months=lookback_months)
    if window is None:
        return None
    start, end, month_count = window
    buckets = spend_by_necessity(db, user, date_from=start, date_to=end)
    return _quantize_money(sum(buckets.values(), Decimal("0")) / month_count)


@dataclass
class RunwayCash:
    operating: Decimal
    emergency_fund: Decimal
    goal_excess: Decimal
    committed: Decimal
    has_unpriced_holdings: bool

    @property
    def total(self) -> Decimal:
        return self.operating + self.emergency_fund + self.goal_excess - self.committed


def runway_cash(
    db: Session, user: User, on_date: date_, monthly_primary: Decimal | None
) -> RunwayCash:
    """
    The money the runway may live off: pillar 1 and pillar 2, nothing else.

    - Operating accounts (`operating_cash`), less the debits already
      scheduled from them: an F24 direct debit is gone even if the bank
      hasn't taken it yet.
    - The emergency fund as the cascade values it (shared accounts split in
      cascade order, holdings from the caches only), since that is what it
      is for.
    - Cash above every goal's target on a goal's account: no goal needs it,
      the cascade would move it on.

    Left out on purpose: the tax provision (already the State's), the cash of
    medium- and long-term goals (a down payment with a date is not living
    money), and idle cash on investment accounts (pillar 4's).
    """
    # Lazy: both modules import this one for the averages.
    from app.services.operating_cash import INVESTMENT_ACCOUNT_TYPES, operating_cash
    from app.services.waterfall import goal_values, list_goals

    operating = operating_cash(db, user, on_date)
    goals = list_goals(db, user, include_completed=False)
    values = goal_values(db, user, goals, monthly_primary)

    emergency = Decimal("0")
    unpriced = False
    for goal in goals:
        if goal.kind != SavingsGoalKind.emergency_fund.value:
            continue
        held, goal_unpriced = values.current[goal.id]
        emergency += held
        unpriced = unpriced or goal_unpriced

    account_types: dict[UUID, str] = {}
    if values.excess:
        rows = db.query(Account.id, Account.type).filter(Account.id.in_(list(values.excess)))
        account_types = {row._mapping["id"]: row._mapping["type"] for row in rows}
    excess = sum(
        (
            amount
            for account_id, amount in values.excess.items()
            if account_types.get(account_id) not in INVESTMENT_ACCOUNT_TYPES
        ),
        Decimal("0"),
    )
    return RunwayCash(
        operating=operating.current,
        emergency_fund=emergency,
        goal_excess=excess,
        committed=operating.committed,
        has_unpriced_holdings=unpriced,
    )


def survival_budget(db: Session, user: User, on_date: date_) -> SurvivalBudget:
    plan = get_or_create_plan(db, user)
    window = _analysis_window(db, user, as_of=on_date, lookback_months=plan.lookback_months)
    monthly_primary: Decimal | None = None
    if window is not None:
        start, end, month_count = window
        buckets = spend_by_necessity(db, user, date_from=start, date_to=end)
        monthly_primary = _quantize_money(
            buckets.get(AllocationBucket.primary.value, Decimal("0")) / month_count
        )

    funds = runway_cash(db, user, on_date, monthly_primary)
    cash = funds.total
    result = SurvivalBudget(
        base_currency=user.base_currency,
        lookback_months=plan.lookback_months,
        months_analysed=0,
        total_cash_balance=_quantize_money(cash),
        operating_cash=_quantize_money(funds.operating),
        emergency_fund=_quantize_money(funds.emergency_fund),
        goal_excess=_quantize_money(funds.goal_excess),
        committed_outflows=_quantize_money(funds.committed),
        has_unpriced_holdings=funds.has_unpriced_holdings,
    )
    if window is None or monthly_primary is None:
        return result

    result.months_analysed = month_count
    result.monthly_primary_expenses = monthly_primary
    result.monthly_total_expenses = _quantize_money(
        sum(buckets.values(), Decimal("0")) / month_count
    )
    result.monthly_income = _quantize_money(
        income_base(db, user, date_from=start, date_to=end) / month_count
    )
    # A zero survival budget means "we don't know yet", not "infinite
    # runway", so it yields None rather than a division by zero. An
    # overdraft reads as no runway, not as negative months.
    if monthly_primary > 0:
        result.months_of_runway = round(float(max(Decimal("0"), cash) / monthly_primary), 1)
    return result


def simulate(
    db: Session, user: User, request: SimulationRequest, on_date: date_
) -> SimulationResponse:
    """
    Apply hypothetical spending cuts to the period's actual spend.

    Read-only despite being a POST — the body is structured, which a GET
    can't carry cleanly. Nothing here writes.

    Precedence: a cut aimed at a specific category wins over a cut aimed at
    the bucket containing it, and that category is then excluded from the
    bucket cut's base. Without the rule, "cut discretionary by 50%" plus
    "cut Netflix by 100%" would free Netflix's spend one and a half times.
    """
    plan = get_or_create_plan(db, user)
    period_start, period_end = period_bounds("monthly", on_date)

    income = income_base(db, user, date_from=period_start, date_to=period_end)
    rows = spend_by_necessity_and_category(
        db, user, date_from=period_start, date_to=period_end
    )

    category_cuts: dict[UUID | None, Decimal] = {}
    bucket_cuts: dict[str | None, Decimal] = {}
    for cut in request.cuts:
        if cut.category_id is not None:
            category_cuts[cut.category_id] = cut.cut_percentage
        elif cut.necessity_level is not None:
            bucket_cuts[cut.necessity_level.value] = cut.cut_percentage

    baseline_by_bucket: dict[str | None, Decimal] = {}
    freed_by_bucket: dict[str | None, Decimal] = {}
    for bucket, category_id, amount in rows:
        baseline_by_bucket[bucket] = baseline_by_bucket.get(bucket, Decimal("0")) + amount

        if category_id in category_cuts:
            cut_percentage = category_cuts[category_id]
        elif bucket in bucket_cuts:
            cut_percentage = bucket_cuts[bucket]
        else:
            cut_percentage = Decimal("0")

        freed = amount * cut_percentage / Decimal("100")
        freed_by_bucket[bucket] = freed_by_bucket.get(bucket, Decimal("0")) + freed

    simulated_buckets: list[SimulatedBucket] = []
    for bucket in SPEND_BUCKETS:
        baseline = baseline_by_bucket.get(bucket.value, Decimal("0"))
        freed = freed_by_bucket.get(bucket.value, Decimal("0"))
        simulated_buckets.append(
            SimulatedBucket(
                bucket=bucket,
                baseline_amount=_quantize_money(baseline),
                simulated_amount=_quantize_money(baseline - freed),
                freed_amount=_quantize_money(freed),
            )
        )

    # Unclassified spend is cut too when a bucket cut can't reach it — it
    # can't, by definition — so it stays in both totals untouched, and the
    # savings figures below stay comparable with allocation_status.
    total_baseline = sum(baseline_by_bucket.values(), Decimal("0"))
    total_freed = sum(freed_by_bucket.values(), Decimal("0"))
    total_simulated = total_baseline - total_freed

    baseline_savings = income - total_baseline
    simulated_savings = income - total_simulated

    baseline_primary = baseline_by_bucket.get(AllocationBucket.primary.value, Decimal("0"))
    freed_primary = freed_by_bucket.get(AllocationBucket.primary.value, Decimal("0"))
    baseline_survival = average_monthly_primary_expenses(
        db, user, as_of=on_date, lookback_months=plan.lookback_months
    )
    # Scale the historical average by the same proportion the cuts remove
    # from this period's primary spend — i.e. "if you made these cuts
    # permanent". An approximation, since the cuts are derived from one
    # period and applied to an average of several.
    simulated_survival = baseline_survival
    if baseline_survival is not None and baseline_primary > 0:
        retained = (baseline_primary - freed_primary) / baseline_primary
        simulated_survival = _quantize_money(baseline_survival * retained)

    return SimulationResponse(
        base_currency=user.base_currency,
        period_start=period_start,
        period_end=period_end,
        income_total=_quantize_money(income),
        buckets=simulated_buckets,
        total_baseline_spend=_quantize_money(total_baseline),
        total_simulated_spend=_quantize_money(total_simulated),
        total_freed=_quantize_money(total_freed),
        baseline_savings_amount=_quantize_money(baseline_savings),
        simulated_savings_amount=_quantize_money(simulated_savings),
        baseline_savings_rate=round(float(baseline_savings / income * 100), 1) if income else 0.0,
        simulated_savings_rate=round(float(simulated_savings / income * 100), 1) if income else 0.0,
        baseline_survival_budget=baseline_survival,
        simulated_survival_budget=simulated_survival,
    )
