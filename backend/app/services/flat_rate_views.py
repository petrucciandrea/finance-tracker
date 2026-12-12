"""
The P.IVA section's read models: a year's summary, its invoices and its F24
payments, serialised against one ledger. They used to be private to
`routers/flat_rate.py`; they moved here when the tax report needed the same
three responses, so the report and the "Fatture" page are one computation.
"""

from datetime import date as date_
from decimal import Decimal

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models import Invoice, TaxPayment, User
from app.schemas import (
    F24Deadline,
    FlatRateSummary,
    FlatRateYearFigures,
    InvoiceStatus,
    TaxComponent,
    TaxPaymentKind,
    TaxPaymentStatus,
)
from app.schemas import FlatRateYear as FlatRateYearSchema
from app.schemas import Invoice as InvoiceSchema
from app.schemas import TaxPayment as TaxPaymentSchema
from app.services import flat_rate as service


def year_schema(ledger: service.Ledger, year: int) -> FlatRateYearSchema:
    params = ledger.params_for(year)
    suggestion = service.suggest_provision_rate(ledger, year)
    switch = service.provision_switch_date(ledger, year)
    return FlatRateYearSchema(
        year=year,
        profitability_coefficient=params.profitability_coefficient,
        substitute_tax_rate=params.substitute_tax_rate,
        substitute_tax_rate_is_automatic=params.substitute_tax_rate_is_automatic,
        startup_last_year=service.startup_last_year(ledger.activity_start),
        inps_rate=params.inps_rate,
        rivalsa_rate=params.rivalsa_rate,
        provision_rate=params.provision_rate,
        load_rate=suggestion.load_rate,
        advance_rate=suggestion.advance_rate,
        needed_rate=suggestion.needed_rate,
        suggested_provision_rate=suggestion.suggested_rate,
        effective_provision_rate=(
            params.provision_rate
            if params.provision_rate is not None
            else suggestion.suggested_rate
        ),
        provision_switch_date=switch,
        suggested_provision_rate_after_switch=(
            service.steady_provision_rate(ledger, year).suggested_rate
            if switch is not None
            else None
        ),
    )


class InvoiceView:
    """Serialises invoices against one ledger, computing each rate once."""

    def __init__(self, ledger: service.Ledger) -> None:
        self.ledger = ledger
        self._rates: dict[tuple[int, bool], Decimal] = {}

    def rate_on(self, day: date_) -> Decimal:
        # The rate only changes by year, and once within the second one.
        switch = service.provision_switch_date(self.ledger, day.year)
        key = (day.year, switch is not None and day > switch)
        if key not in self._rates:
            self._rates[key] = service.provision_rate_on(self.ledger, day)
        return self._rates[key]

    def __call__(self, invoice: Invoice) -> InvoiceSchema:
        year = service.fiscal_year_of(invoice)
        # Taxes follow the collection, the provision rate the issue date.
        breakdown = service.invoice_breakdown(
            invoice, self.ledger.params_for(year), self.rate_on(invoice.issue_date)
        )
        transaction = invoice.transaction
        return InvoiceSchema(
            id=invoice.id,
            number=invoice.number,
            client=invoice.client,
            issue_date=invoice.issue_date,
            collected_on=invoice.collected_on,
            amount=invoice.amount,
            rivalsa_rate=invoice.rivalsa_rate,
            rivalsa_amount=breakdown.rivalsa_amount,
            stamp_duty=invoice.stamp_duty,
            stamp_duty_amount=breakdown.stamp_duty_amount,
            sdi_delivered_on=invoice.sdi_delivered_on,
            total=breakdown.total,
            fiscal_year=year,
            provision_rate=invoice.provision_rate,
            applied_provision_rate=breakdown.applied_provision_rate,
            taxable_base=breakdown.taxable_base,
            substitute_tax=breakdown.substitute_tax,
            inps=breakdown.inps,
            substitute_tax_advance=breakdown.substitute_tax_advance,
            inps_advance=breakdown.inps_advance,
            to_provision=breakdown.to_provision,
            transaction_id=invoice.transaction_id,
            owns_transaction=invoice.owns_transaction,
            transaction_account_id=transaction.account_id if transaction else None,
            transaction_deleted=bool(transaction and transaction.deleted_at is not None),
            notes=invoice.notes,
            created_at=invoice.created_at,
        )


def payment_schema(payment: TaxPayment) -> TaxPaymentSchema:
    leg = payment.transaction
    if payment.status == "scheduled":
        account_id = payment.account_id
    else:
        account_id = leg.account_id if leg is not None and leg.deleted_at is None else None
    return TaxPaymentSchema(
        id=payment.id,
        status=TaxPaymentStatus(payment.status),
        paid_on=payment.paid_on,
        fiscal_year=payment.fiscal_year,
        component=TaxComponent(payment.component),
        kind=TaxPaymentKind(payment.kind),
        amount=payment.amount,
        notes=payment.notes,
        transaction_id=payment.transaction_id,
        owns_transaction=payment.owns_transaction,
        account_id=account_id,
        created_at=payment.created_at,
    )


def summary_deadlines(ledger: service.Ledger, year: int, today: date_) -> list[service.Deadline]:
    """
    The year's deadlines and the next one's, plus any of the year before that
    is past due with nothing paid or scheduled against it. Those are what the
    banner calls overdue (it looks a year back), and the page must show them
    or there's nowhere to record them from.
    """
    overdue = [
        d
        for d in service.deadlines_in(ledger, (year - 1,), today)
        if d.amount_due > 0 and not d.is_arranged and d.due_date < today
    ]
    return overdue + service.deadlines(ledger, year, today)


def build_summary(db: Session, user: User, year: int) -> FlatRateSummary:
    """The year's figures, today's position and the deadlines around it."""
    today = date_.today()
    service.get_or_create_year(db, user, year)
    ledger = service.load_ledger(db, user)
    as_of = min(today, date_(year, 12, 31))

    figures = service.year_figures(ledger, year, as_of)
    view = InvoiceView(ledger)
    to_provision = sum(
        (
            view(inv).to_provision
            for inv in ledger.invoices
            if inv.collected_on is not None
            and inv.collected_on.year == year
            and inv.collected_on <= as_of
        ),
        Decimal("0"),
    )
    issued = (
        db.query(Invoice)
        .filter(
            Invoice.user_id == user.id,
            Invoice.deleted_at.is_(None),
            func.extract("year", Invoice.issue_date) == year,
        )
        .all()
    )
    outstanding = sum(
        (service.invoice_total(inv) for inv in issued if inv.collected_on is None),
        Decimal("0"),
    )

    position = service.tax_position(ledger, today)
    requirement = service.cash_requirement(ledger, today)
    provision = service.provision_status(db, user)
    requirement_base = service.liability_in_base_currency(db, user, requirement, today)
    db.commit()  # the year row, plus any price/rate cache rows filled in above

    return FlatRateSummary(
        year=year,
        as_of=as_of,
        params=year_schema(ledger, year),
        figures=FlatRateYearFigures(
            revenue=figures.revenue,
            revenue_limit=service.REVENUE_LIMIT,
            taxable_base=figures.taxable_base,
            inps=figures.inps,
            inps_deducted=figures.inps_deducted,
            substitute_tax=figures.substitute_tax,
            liability=figures.liability,
            advances_due=service.advances_due(ledger, year).total,
            paid=service.paid(ledger, fiscal_year=year),
            stamp_duty=sum(
                (v for (y, _), v in service.stamp_duty_by_quarter(ledger).items() if y == year),
                Decimal("0"),
            ),
            stamp_duty_paid=service.stamp_duty_paid(ledger, fiscal_year=year),
            to_provision=to_provision,
            outstanding=outstanding,
            invoice_count=len(issued),
        ),
        tax_liability=position.net,
        tax_debt=position.debt,
        tax_credit=position.credit,
        cash_requirement=requirement,
        provision=provision,
        gap=provision.total_base_currency - requirement_base,
        deadlines=[
            F24Deadline(
                due_date=d.due_date,
                fiscal_year=d.fiscal_year,
                component=TaxComponent(d.component),
                kind=TaxPaymentKind(d.kind),
                amount_due=d.amount_due,
                amount_paid=d.amount_paid,
                amount_scheduled=d.amount_scheduled,
                scheduled_on=d.scheduled_on,
                is_estimate=d.is_estimate,
            )
            for d in summary_deadlines(ledger, year, today)
        ],
    )


def invoices(
    db: Session, user: User, *, year: int | None = None, status_filter: InvoiceStatus | None = None
) -> list[InvoiceSchema]:
    """
    `year` matches an invoice issued *or* collected in it: a December
    invoice paid in January belongs to both years' lists — issued in one,
    taxed in the other.
    """
    query = db.query(Invoice).filter(Invoice.user_id == user.id, Invoice.deleted_at.is_(None))
    if year is not None:
        query = query.filter(
            or_(
                func.extract("year", Invoice.issue_date) == year,
                func.extract("year", Invoice.collected_on) == year,
            )
        )
    if status_filter == InvoiceStatus.collected:
        query = query.filter(Invoice.collected_on.isnot(None))
    elif status_filter == InvoiceStatus.outstanding:
        query = query.filter(Invoice.collected_on.is_(None))
    rows = query.order_by(Invoice.issue_date.desc(), Invoice.created_at.desc()).all()
    view = InvoiceView(service.load_ledger(db, user))
    return [view(invoice) for invoice in rows]


def payments(db: Session, user: User, *, year: int | None = None) -> list[TaxPaymentSchema]:
    """`year` matches the year paid *or* the fiscal year it's for."""
    query = db.query(TaxPayment).filter(
        TaxPayment.user_id == user.id, TaxPayment.deleted_at.is_(None)
    )
    if year is not None:
        query = query.filter(
            or_(
                func.extract("year", TaxPayment.paid_on) == year,
                TaxPayment.fiscal_year == year,
            )
        )
    rows = query.order_by(TaxPayment.paid_on.desc(), TaxPayment.created_at.desc()).all()
    return [payment_schema(p) for p in rows]
