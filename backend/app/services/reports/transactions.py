"""
Movements report: the list's filters, all rows at once, oldest first. With one
account and no other filter it is a statement: opening balance, a running
balance per row, closing balance.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.models import Account, Category, Transaction, User
from app.schemas import (
    TransactionsReport,
    TransactionsReportParams,
    TransactionsReportRow,
    TransactionType,
)
from app.services import credits as credits_service
from app.services.ownership import get_owned_account
from app.services.reports.csv_export import Cell, format_cell, to_csv
from app.services.transaction_filters import filtered_transactions_query

# Well above a year of a busy account; past it the page would be unreadable and the
# response heavy, so the user narrows the period instead.
MAX_ROWS = 10_000

_TYPE_LABELS = {"expense": "Uscita", "income": "Entrata", "transfer": "Giroconto"}


def _account_balance(
    db: Session, account: Account, *, before: date | None = None, through: date | None = None
) -> Decimal:
    query = db.query(func.coalesce(func.sum(Transaction.amount), 0)).filter(
        Transaction.account_id == account.id, Transaction.deleted_at.is_(None)
    )
    if before is not None:
        query = query.filter(Transaction.date < before)
    if through is not None:
        query = query.filter(Transaction.date <= through)
    return Decimal(str(query.scalar()))


def build(db: Session, user: User, params: TransactionsReportParams) -> TransactionsReport:
    account = get_owned_account(db, params.account_id, user) if params.account_id else None

    query = filtered_transactions_query(db, user, params)
    if query.count() > MAX_ROWS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"More than {MAX_ROWS} movements: narrow the period or the filters",
        )
    rows = (
        query.options(selectinload(Transaction.counterpart))
        .order_by(Transaction.date, Transaction.created_at, Transaction.id)
        .all()
    )
    credits_service.attach_repaid(db, rows)

    # Deleted accounts and categories included: history keeps pointing at them.
    accounts = {a.id: a for a in db.query(Account).filter(Account.user_id == user.id)}
    categories = {c.id: c for c in db.query(Category).filter(Category.user_id == user.id)}

    # A running balance only means something over every movement of the account.
    is_statement = account is not None and not (
        params.category_id or params.type or params.kind or params.currency
    )
    opening = closing = None
    if account is not None:
        opening = (
            _account_balance(db, account, before=params.date_from)
            if params.date_from
            else Decimal("0")
        )
        closing = _account_balance(db, account, through=params.date_to)

    running = opening
    report_rows: list[TransactionsReportRow] = []
    total_in = total_out = Decimal("0")
    for t in rows:
        amount_base = Decimal(str(t.amount_base_currency))
        if amount_base > 0:
            total_in += amount_base
        else:
            total_out += amount_base
        row_balance = None
        if is_statement and running is not None:
            running += Decimal(str(t.amount))
            row_balance = running
        row_account = accounts[t.account_id]
        category = categories.get(t.category_id) if t.category_id else None
        counterpart = t.counterpart
        repays = getattr(t, "repays", ())
        report_rows.append(
            TransactionsReportRow(
                id=t.id,
                date=t.date,
                account_id=t.account_id,
                account_name=row_account.name,
                account_deleted=row_account.deleted_at is not None,
                category_id=t.category_id,
                category_name=category.name if category else None,
                description=t.description,
                type=TransactionType(t.type),
                amount=t.amount,
                currency=t.currency,
                amount_base_currency=t.amount_base_currency,
                exchange_rate=t.exchange_rate,
                lent_amount=t.lent_amount,
                repaid_amount=getattr(t, "repaid_amount", None),
                repays_total=(
                    sum((link["amount"] for link in repays), Decimal("0")) if repays else None
                ),
                repayment_excess=t.repayment_excess,
                awaiting_credit=t.awaiting_credit,
                is_refund=t.refunds_transaction_id is not None,
                counterpart_account_name=(
                    accounts[counterpart.account_id].name
                    if counterpart is not None and counterpart.account_id in accounts
                    else None
                ),
                running_balance=row_balance,
            )
        )

    category = categories.get(params.category_id) if params.category_id else None
    return TransactionsReport(
        generated_at=datetime.now(UTC),
        base_currency=user.base_currency,
        date_from=params.date_from,
        date_to=params.date_to,
        account_id=account.id if account else None,
        account_name=account.name if account else None,
        account_currency=account.currency if account else None,
        category_id=params.category_id,
        category_name=category.name if category else None,
        type=params.type,
        kind=params.kind,
        rows=report_rows,
        total_in_base_currency=total_in,
        total_out_base_currency=total_out,
        opening_balance=opening,
        closing_balance=closing,
    )


def _note(row: TransactionsReportRow) -> str:
    """What the row is beyond its type, worded for the spreadsheet."""
    notes: list[str] = []
    if row.lent_amount is not None:
        notes.append(f"anticipato per altri {format_cell(row.lent_amount)}, "
                     f"rientrato {format_cell(row.repaid_amount or Decimal('0'))}")
    if row.repays_total is not None:
        notes.append(f"rimborso di crediti {format_cell(row.repays_total)}")
    if row.repayment_excess:
        notes.append(f"eccedenza {format_cell(row.repayment_excess)}")
    if row.awaiting_credit:
        notes.append("anticipo ricevuto, in attesa della spesa")
    if row.is_refund:
        notes.append("reso")
    if row.counterpart_account_name:
        verb = "verso" if row.amount < 0 else "da"
        notes.append(f"giroconto {verb} {row.counterpart_account_name}")
    return "; ".join(notes)


def to_csv_bytes(report: TransactionsReport) -> bytes:
    header = [
        "Data", "Conto", "Categoria", "Descrizione", "Tipo", "Importo", "Valuta",
        f"Importo {report.base_currency}", "Cambio", "Note",
    ]
    statement = any(r.running_balance is not None for r in report.rows)
    if statement:
        header.append("Saldo")
    rows: list[list[Cell]] = []
    for r in report.rows:
        line: list[Cell] = [
            r.date,
            r.account_name + (" (eliminato)" if r.account_deleted else ""),
            r.category_name,
            r.description,
            _TYPE_LABELS[r.type.value],
            r.amount,
            r.currency,
            r.amount_base_currency,
            r.exchange_rate,
            _note(r),
        ]
        if statement:
            line.append(r.running_balance)
        rows.append(line)
    return to_csv(header, rows)


def filename(report: TransactionsReport) -> str:
    start = report.date_from.isoformat() if report.date_from else "inizio"
    end = report.date_to.isoformat() if report.date_to else "oggi"
    return f"movimenti_{start}_{end}.csv"
