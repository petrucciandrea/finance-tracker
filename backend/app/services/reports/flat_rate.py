"""
The P.IVA year for the accountant: figures on a cash basis, invoices, F24s.
Built from `flat_rate_views`, the same read models the "Fatture" page uses.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import User
from app.schemas import FlatRateReport, FlatRateReportParams, TaxPaymentStatus
from app.services import flat_rate as service
from app.services import flat_rate_views as views
from app.services.reports.csv_export import Cell, to_csv


def build(db: Session, user: User, params: FlatRateReportParams) -> FlatRateReport:
    year = params.year if params.year is not None else date.today().year
    summary = views.build_summary(db, user, year)
    invoices = sorted(views.invoices(db, user, year=year), key=lambda i: i.issue_date)
    payments = sorted(views.payments(db, user, year=year), key=lambda p: p.paid_on)
    return FlatRateReport(
        generated_at=datetime.now(UTC),
        base_currency=user.base_currency,
        year=year,
        summary=summary,
        invoices=invoices,
        payments=payments,
    )


def to_csv_bytes(report: FlatRateReport) -> bytes:
    """
    Long format, as the other reports: the year's figures first, then one row
    per invoice and per F24. Amounts are in EUR (the regime's currency).
    """
    header = [
        "Sezione", "Voce", "Data", "Data incasso / anno fiscale", "Cliente / tributo",
        "Importo EUR", "Imponibile EUR", "Imposta EUR", "INPS EUR", "Stato",
    ]
    f = report.summary.figures
    empty: list[Cell] = [None] * 7

    def figure(label: str, value: Decimal) -> list[Cell]:
        return ["Anno", label, None, None, None, value, *empty[:4]]

    rows: list[list[Cell]] = [
        figure("Ricavi incassati", f.revenue),
        figure("Reddito imponibile", f.taxable_base),
        figure("INPS dovuta", f.inps),
        figure("INPS versata dedotta", f.inps_deducted),
        figure("Imposta sostitutiva", f.substitute_tax),
        figure("Totale imposta + INPS", f.liability),
        figure("Acconti dovuti nell'anno", f.advances_due),
        figure("Versato per l'anno (imposta + INPS)", f.paid),
        figure("Bollo dovuto", f.stamp_duty),
        figure("Bollo versato", f.stamp_duty_paid),
        figure("Fatture emesse da incassare", f.outstanding),
    ]
    for invoice in report.invoices:
        collected = invoice.collected_on
        rows.append([
            "Fatture",
            invoice.number or "(senza numero)",
            invoice.issue_date,
            collected,
            invoice.client,
            invoice.total,
            invoice.taxable_base,
            invoice.substitute_tax,
            invoice.inps,
            "incassata" if collected is not None else "da incassare",
        ])
    for payment in report.payments:
        rows.append([
            "F24",
            service.payment_label(payment.component.value, payment.kind.value,
                                  payment.fiscal_year),
            payment.paid_on,
            str(payment.fiscal_year),
            None,
            payment.amount,
            None,
            None,
            None,
            "pagato" if payment.status == TaxPaymentStatus.paid else "programmato",
        ])
    return to_csv(header, rows)


def filename(report: FlatRateReport) -> str:
    return f"piva_{report.year}.csv"
