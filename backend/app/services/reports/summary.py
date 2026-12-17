"""
Summary of a month or a year: income, spend by category and by necessity,
savings, and the plan's 50/25/15/10 against what happened.

Every figure comes from the functions the planning page uses (`necessity`,
`planning.allocation_between`), so the report and the screen can't disagree on
what counts as income (repayments and advances don't, P.IVA income counts net
of its taxes) or as spend (the own share only, returns netted in the month they
come back, F24s left out).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Category, User
from app.schemas import (
    AllocationBucket,
    SummaryCategoryRow,
    SummaryMonthRow,
    SummaryReport,
    SummaryReportParams,
    SummaryReportPeriod,
)
from app.services import necessity, planning
from app.services.periods import add_months, period_bounds
from app.services.reports.csv_export import Cell, to_csv

_BUCKET_LABELS = {
    AllocationBucket.primary: "Spese primarie",
    AllocationBucket.useful: "Spese utili",
    AllocationBucket.discretionary: "Spese accessorie",
    AllocationBucket.savings: "Risparmio",
}

def _spend_total(db: Session, user: User, start: date, end: date) -> Decimal:
    return sum(
        necessity.spend_by_necessity(db, user, date_from=start, date_to=end).values(),
        Decimal("0"),
    )


def _by_category(db: Session, user: User, start: date, end: date) -> list[SummaryCategoryRow]:
    # An override can split one category over several buckets: add them back up.
    totals: dict[UUID | None, Decimal] = {}
    for _bucket, category_id, amount in necessity.spend_by_necessity_and_category(
        db, user, date_from=start, date_to=end
    ):
        totals[category_id] = totals.get(category_id, Decimal("0")) + amount

    ids = [i for i in totals if i is not None]
    # Deleted ones too: past spend keeps pointing at them.
    categories = {
        c.id: c
        for c in db.query(Category).filter(Category.user_id == user.id, Category.id.in_(ids))
    } if ids else {}
    parent_ids = {c.parent_id for c in categories.values() if c.parent_id is not None}
    parents = {
        c.id: c for c in db.query(Category).filter(Category.id.in_(parent_ids))
    } if parent_ids else {}

    rows: list[SummaryCategoryRow] = []
    for category_id, amount in totals.items():
        if amount == 0:
            continue
        category = categories.get(category_id) if category_id else None
        parent = parents.get(category.parent_id) if category and category.parent_id else None
        rows.append(
            SummaryCategoryRow(
                category_id=category_id,
                category_name=category.name if category else None,
                parent_id=parent.id if parent else None,
                parent_name=parent.name if parent else None,
                amount=amount,
            )
        )
    rows.sort(key=lambda r: -r.amount)
    return rows


def build(db: Session, user: User, params: SummaryReportParams) -> SummaryReport:
    today = date.today()
    on = params.date or today
    period_key = "monthly" if params.period == SummaryReportPeriod.month else "yearly"
    start, end = period_bounds(period_key, on)

    allocation = planning.allocation_between(db, user, start, end)
    spend_total = _spend_total(db, user, start, end)
    income_base = allocation.income_total
    savings = income_base - spend_total

    months: list[SummaryMonthRow] = []
    if params.period == SummaryReportPeriod.year:
        month = start
        while month <= end and month <= today:
            month_end = period_bounds("monthly", month)[1]
            income = planning.income_base(db, user, date_from=month, date_to=month_end)
            spend = _spend_total(db, user, month, month_end)
            months.append(
                SummaryMonthRow(month=month, income=income, spend=spend, savings=income - spend)
            )
            month = add_months(month, 1)

    return SummaryReport(
        generated_at=datetime.now(UTC),
        base_currency=user.base_currency,
        period=params.period,
        period_start=start,
        period_end=end,
        is_partial=end >= today,
        income_total=sum(
            (row.total_amount_base_currency for row in allocation.income_breakdown),
            Decimal("0"),
        ),
        spend_total=spend_total,
        savings=savings,
        savings_rate=round(float(savings / income_base * 100), 1) if income_base else None,
        allocation=allocation,
        expense_by_category=_by_category(db, user, start, end),
        months=months,
    )


def to_csv_bytes(report: SummaryReport) -> bytes:
    """
    Long format (section, item, amount, …): one table a spreadsheet can pivot,
    rather than several blocks with different columns.
    """
    header = ["Sezione", "Voce", "Importo", "Obiettivo del piano", "% sul reddito del piano"]
    rows: list[list[Cell]] = [
        ["Totali", "Entrate", report.income_total, None, None],
        ["Totali", "Imposte e contributi P.IVA (stima)", report.allocation.income_taxes, None,
         None],
        ["Totali", "Entrate nette considerate dal piano", report.allocation.income_total, None,
         None],
        ["Totali", "Uscite", report.spend_total, None, None],
        ["Totali", "Risparmio", report.savings, None, None],
    ]
    base = report.allocation.income_total
    for bucket in report.allocation.buckets:
        share = (bucket.actual_amount / base * 100).quantize(Decimal("0.1")) if base else None
        rows.append([
            "Piano", _BUCKET_LABELS[bucket.bucket], bucket.actual_amount, bucket.target_amount,
            share,
        ])
    if report.allocation.unclassified_amount:
        rows.append(["Piano", "Spese non classificate", report.allocation.unclassified_amount,
                     None, None])
    for category in report.expense_by_category:
        name = category.category_name or "Senza categoria"
        if category.parent_name:
            name = f"{category.parent_name} > {name}"
        rows.append(["Uscite per categoria", name, category.amount, None, None])
    for income in report.allocation.income_breakdown:
        name = income.category_name or "Senza categoria"
        if income.excluded_from_income_base:
            name += " (fuori dal piano)"
        rows.append(["Entrate per categoria", name, income.total_amount_base_currency, None, None])
    for month in report.months:
        label = month.month.strftime("%Y-%m")
        rows.append(["Entrate del mese", label, month.income, None, None])
        rows.append(["Uscite del mese", label, month.spend, None, None])
        rows.append(["Risparmio del mese", label, month.savings, None, None])
    return to_csv(header, rows)


def filename(report: SummaryReport) -> str:
    if report.period == SummaryReportPeriod.year:
        return f"riepilogo_{report.period_start.year}.csv"
    return f"riepilogo_{report.period_start.strftime('%Y-%m')}.csv"
