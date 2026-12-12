"""
Net worth on a date, with its detail: the same `NetWorthTimeline.snapshot` the
history chart draws, so the report for 31 December and the chart's point on that
day are one number.

Today's report therefore uses the latest daily close, not the live quote of
`/portfolio/net-worth`: the two can differ by the day's move.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models import User
from app.schemas import (
    NetWorthReport,
    NetWorthReportAccount,
    NetWorthReportHolding,
    NetWorthReportParams,
    NetWorthReportPhysicalAsset,
    PhysicalAssetKind,
)
from app.services.net_worth_timeline import QUOTE_LOOKBACK_DAYS, NetWorthTimeline
from app.services.reports.csv_export import Cell, to_csv

# 0 - x rather than -x: Decimal keeps a sign on zero, and "-0,00" would land in the CSV.
ZERO = Decimal("0")

_ACCOUNT_TYPES = {
    "checking": "Conto corrente",
    "savings": "Risparmio",
    "credit_card": "Carta di credito",
    "investment": "Investimento",
    "crypto_wallet": "Wallet crypto",
    "cash": "Contanti",
}


def build(db: Session, user: User, params: NetWorthReportParams) -> NetWorthReport:
    today = date.today()
    on = params.date or today
    if on > today:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Net worth can't be reported on a future date",
        )

    timeline = NetWorthTimeline(db, user)
    timeline.load_quotes(on - timedelta(days=QUOTE_LOOKBACK_DAYS), on)
    snapshot = timeline.snapshot(on)
    tax_debt, tax_credit = timeline.tax_position_on(on)
    # Persist the price/rate cache rows filled in above, as /history does.
    db.commit()

    accounts = sorted(snapshot.accounts, key=lambda line: -line.balance_base)
    account_names = {a.id: a.name for a in timeline.accounts.values()}
    holdings = sorted(
        snapshot.holding_lines,
        key=lambda h: -(h.value_base if h.value_base is not None else Decimal("0")),
    )

    return NetWorthReport(
        generated_at=datetime.now(UTC),
        base_currency=user.base_currency,
        date=on,
        total_net_worth=snapshot.net_worth,
        total_cash_balance=snapshot.cash,
        total_holdings_value=snapshot.holdings,
        total_physical_assets_value=snapshot.physical,
        total_credits_value=snapshot.credits,
        total_advances_value=snapshot.advances,
        total_tax_liability=snapshot.liabilities,
        total_tax_debt=tax_debt,
        total_tax_credit=tax_credit,
        accounts=[
            NetWorthReportAccount(
                account_id=line.account.id,
                account_name=line.account.name,
                account_type=line.account.type,
                currency=line.account.currency,
                closed_at=line.account.closed_at,
                balance=line.balance,
                balance_base_currency=line.balance_base,
            )
            for line in accounts
        ],
        holdings=[
            NetWorthReportHolding(
                account_id=h.account_id,
                account_name=account_names.get(h.account_id, ""),
                asset_id=h.asset.id,
                symbol=h.asset.symbol,
                name=h.asset.name,
                asset_type=h.asset.asset_type,
                quantity=h.quantity,
                currency=h.asset.currency,
                price=h.price,
                value_base_currency=h.value_base,
            )
            for h in holdings
        ],
        physical_assets=[
            NetWorthReportPhysicalAsset(
                id=p.asset.id,
                name=p.asset.name,
                kind=PhysicalAssetKind(p.asset.kind),
                value_base_currency=p.value_base,
            )
            for p in snapshot.physical_lines
        ],
        has_unpriced=any(h.value_base is None for h in snapshot.holding_lines)
        or any(p.value_base is None for p in snapshot.physical_lines),
    )


def to_csv_bytes(report: NetWorthReport) -> bytes:
    """Long format: section, item, detail, quantity, original amount, value in base."""
    header = [
        "Sezione", "Voce", "Dettaglio", "Quantità", "Importo", "Valuta",
        f"Valore {report.base_currency}",
    ]
    rows: list[list[Cell]] = []
    for a in report.accounts:
        detail = _ACCOUNT_TYPES.get(a.account_type, a.account_type)
        if a.closed_at is not None:
            detail += f", chiuso il {a.closed_at.isoformat()}"
        rows.append(["Conti", a.account_name, detail, None, a.balance, a.currency,
                     a.balance_base_currency])
    for h in report.holdings:
        rows.append([
            "Titoli", f"{h.symbol} {h.name}",
            h.account_name + ("" if h.price is not None else ", non quotato"),
            h.quantity, h.price, h.currency, h.value_base_currency,
        ])
    for p in report.physical_assets:
        kind = "Veicolo" if p.kind == PhysicalAssetKind.vehicle else "Metallo prezioso"
        if p.value_base_currency is None:
            kind += ", non quotato"
        rows.append(["Beni", p.name, kind, None, None, None, p.value_base_currency])
    base = report.base_currency
    rows += [
        ["Crediti", "Spese anticipate per altri, da rientrare", None, None, None, None,
         report.total_credits_value],
        ["Debiti", "Anticipi ricevuti per spese non ancora fatte", None, None, None, None,
         ZERO - report.total_advances_value],
        ["Debiti", "Tasse P.IVA maturate e non pagate", None, None, None, None,
         ZERO - report.total_tax_debt],
        ["Crediti", "Tasse P.IVA versate in anticipo", None, None, None, None,
         report.total_tax_credit],
        ["Totale", "Patrimonio netto", f"al {report.date.isoformat()}, in {base}", None, None,
         None, report.total_net_worth],
    ]
    return to_csv(header, rows)


def filename(report: NetWorthReport) -> str:
    return f"patrimonio_{report.date.isoformat()}.csv"
