"""
Net worth on any past date, from what was recorded and the quotes of that day.

This used to live inside the `/portfolio/history` loop, as totals only. It moved
here when the net-worth report needed the same figure on one date with its
detail: the chart and the report now run the same code, so the point the chart
draws on 31 December and the report printed for that day can't disagree.

Unlike `/portfolio/net-worth` (today's live quotes), every price is the latest
daily quote on or before the date, and cash is the sum of the movements' frozen
base-currency amounts.
"""

from dataclasses import dataclass, field
from datetime import date as date_
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Account, Asset, AssetTransaction, PhysicalAsset, Transaction, User
from app.services import asset_prices as asset_prices_service
from app.services import credits as credits_service
from app.services import flat_rate as flat_rate_service
from app.services import physical_assets as physical_assets_service
from app.services.asset_prices import AssetPriceUnavailable
from app.services.exchange_rates import ExchangeRateUnavailable, get_rate, get_rate_history
from app.services.net_worth import user_asset_transactions_query

# Prices and rates are fetched from this many days before the first date asked
# for: a date takes the last quote on or before it, and one on a weekend or a
# holiday (1 January) has none of its own, so the asset would read as unpriced.
QUOTE_LOOKBACK_DAYS = 7


@dataclass
class AccountLine:
    account: Account
    balance: Decimal  # in the account's currency
    balance_base: Decimal  # frozen rates


@dataclass
class HoldingLine:
    account_id: UUID
    asset: Asset
    quantity: Decimal
    price: Decimal | None  # None: no quote on or before the date
    value_base: Decimal | None


@dataclass
class PhysicalLine:
    asset: PhysicalAsset
    value_base: Decimal | None  # None: a metal without a spot quote


@dataclass
class Snapshot:
    on: date_
    cash: Decimal
    holdings: Decimal  # priced positions only
    physical: Decimal  # priced assets only
    credits: Decimal
    advances: Decimal
    liabilities: Decimal  # the P.IVA tax liability (negative = credit)
    accounts: list[AccountLine] = field(default_factory=list)
    holding_lines: list[HoldingLine] = field(default_factory=list)
    physical_lines: list[PhysicalLine] = field(default_factory=list)

    @property
    def net_worth(self) -> Decimal:
        return (
            self.cash
            + self.holdings
            + self.physical
            + self.credits
            - self.advances
            - self.liabilities
        )


class NetWorthTimeline:
    """
    Load once, then ask for any number of dates. `load_quotes` must cover the
    dates asked for: prices and rates are fetched (and cached) per range, and a
    date outside it falls back to a single-day lookup.
    """

    def __init__(self, db: Session, user: User) -> None:
        self.db = db
        self.user = user
        self.asset_transactions = (
            user_asset_transactions_query(db, user).order_by(AssetTransaction.date).all()
        )
        self.cash_transactions = (
            db.query(Transaction)
            .join(Account, Account.id == Transaction.account_id)
            .filter(
                Account.user_id == user.id,
                Account.deleted_at.is_(None),
                Transaction.deleted_at.is_(None),
            )
            .order_by(Transaction.date)
            .all()
        )
        self.accounts = {
            a.id: a
            for a in db.query(Account).filter(
                Account.user_id == user.id, Account.deleted_at.is_(None)
            )
        }
        # Sold ones too: they were part of net worth until the day they left.
        self.physical_assets = (
            physical_assets_service.user_physical_assets_query(db, user).all()
        )
        # Loaded once; the tax liability on each date is then pure math.
        self.ledger = flat_rate_service.load_ledger(db, user)
        self.credit_ledger = credits_service.load_credit_ledger(db, user)
        self.assets_by_id: dict[UUID, Asset] = {
            tx.asset_id: tx.asset for tx in self.asset_transactions
        }
        self.metal_assets: dict[str, Asset] = {}
        self.price_history: dict[UUID, dict[date_, Decimal]] = {}
        self.rate_history: dict[str, dict[date_, Decimal]] = {}

    def earliest_movement(self) -> date_ | None:
        """
        The first account or portfolio movement. Physical assets only count
        when there are no movements at all: a car bought years before tracking
        began would otherwise start the chart with years of "net worth = the car".
        """
        dates = [tx.date for tx in self.asset_transactions] + [
            tx.date for tx in self.cash_transactions
        ]
        if not dates:
            dates = [
                d for a in self.physical_assets if (d := physical_assets_service.acquired_on(a))
            ]
        return min(dates) if dates else None

    def load_quotes(self, quotes_from: date_, until: date_) -> None:
        """
        One historical fetch per asset/currency backfills the whole range.
        Missing data for one asset shouldn't fail the rest, so a failed fetch
        just leaves that asset unpriced.
        """
        db = self.db
        for asset_id, asset in self.assets_by_id.items():
            try:
                self.price_history[asset_id] = asset_prices_service.get_price_history(
                    db, asset, quotes_from, until
                )
            except AssetPriceUnavailable:
                self.price_history[asset_id] = {}

        # Metals price through the seeded `metal` assets, so their history
        # comes from the same backfill as holdings.
        for metal in {a.metal for a in self.physical_assets if a.kind == "metal" and a.metal}:
            metal_asset = physical_assets_service.metal_asset(db, metal)
            if metal_asset is None:
                continue
            self.metal_assets[metal] = metal_asset
            try:
                self.price_history[metal_asset.id] = asset_prices_service.get_price_history(
                    db, metal_asset, quotes_from, until
                )
            except AssetPriceUnavailable:
                self.price_history[metal_asset.id] = {}

        currencies = {asset.currency for asset in self.assets_by_id.values()}
        currencies |= {asset.currency for asset in self.metal_assets.values()}
        currencies |= {a.currency for a in self.physical_assets if a.kind == "vehicle"}
        if not self.ledger.is_empty():
            currencies.add(flat_rate_service.CURRENCY)
        for currency in currencies:
            if currency == self.user.base_currency:
                continue
            try:
                self.rate_history[currency] = get_rate_history(
                    db, currency, self.user.base_currency, quotes_from, until
                )
            except ExchangeRateUnavailable:
                self.rate_history[currency] = {}

    def rate_on(self, currency: str, on_date: date_) -> Decimal:
        if currency == self.user.base_currency:
            return Decimal("1")
        series = self.rate_history.get(currency, {})
        available = [d for d in series if d <= on_date]
        if available:
            return series[max(available)]
        try:
            return get_rate(self.db, currency, self.user.base_currency, on_date)
        except ExchangeRateUnavailable:
            return Decimal("1")

    def price_on(self, asset_id: UUID, on_date: date_) -> Decimal | None:
        series = self.price_history.get(asset_id, {})
        available = [d for d in series if d <= on_date]
        return series[max(available)] if available else None

    def snapshot(self, on_date: date_) -> Snapshot:
        # Cash: Transaction.amount_base_currency is already the frozen
        # conversion from the day it happened — reused, not re-converted.
        per_account: dict[UUID, tuple[Decimal, Decimal]] = {}
        for tx in self.cash_transactions:
            if tx.date > on_date:
                continue
            amount, base = per_account.get(tx.account_id, (Decimal("0"), Decimal("0")))
            per_account[tx.account_id] = (
                amount + Decimal(str(tx.amount)),
                base + Decimal(str(tx.amount_base_currency)),
            )
        accounts = [
            AccountLine(account=self.accounts[account_id], balance=amount, balance_base=base)
            for account_id, (amount, base) in per_account.items()
        ]

        quantities: dict[tuple[UUID, UUID], Decimal] = {}
        for atx in self.asset_transactions:
            if atx.date > on_date:
                continue
            key = (atx.account_id, atx.asset_id)
            quantity = Decimal(str(atx.quantity))
            quantities[key] = quantities.get(key, Decimal("0")) + (
                quantity if atx.type == "buy" else -quantity
            )
        holding_lines: list[HoldingLine] = []
        for (account_id, asset_id), quantity in quantities.items():
            if quantity <= 0:
                continue
            asset = self.assets_by_id[asset_id]
            price = self.price_on(asset_id, on_date)
            holding_lines.append(
                HoldingLine(
                    account_id=account_id,
                    asset=asset,
                    quantity=quantity,
                    price=price,
                    value_base=(
                        quantity * price * self.rate_on(asset.currency, on_date)
                        if price is not None
                        else None
                    ),
                )
            )

        physical_lines: list[PhysicalLine] = []
        for physical_asset in self.physical_assets:
            if physical_asset.kind == "vehicle":
                if physical_assets_service.is_held_on(physical_asset, on_date):
                    physical_lines.append(
                        PhysicalLine(
                            asset=physical_asset,
                            value_base=physical_assets_service.vehicle_value(
                                physical_asset, on_date
                            )
                            * self.rate_on(physical_asset.currency, on_date),
                        )
                    )
                continue
            grams = physical_assets_service.grams_held_on(physical_asset, on_date)
            if grams <= 0:
                continue
            metal_asset = self.metal_assets.get(physical_asset.metal or "")
            spot = self.price_on(metal_asset.id, on_date) if metal_asset else None
            value = None
            if metal_asset is not None and spot is not None:
                fine_grams = grams * Decimal(str(physical_asset.purity))
                value = physical_assets_service.metal_value_usd(
                    fine_grams, spot
                ) * self.rate_on(metal_asset.currency, on_date)
            physical_lines.append(PhysicalLine(asset=physical_asset, value_base=value))

        liabilities = (
            Decimal("0")
            if self.ledger.is_empty()
            else flat_rate_service.tax_liability(self.ledger, on_date)
            * self.rate_on(flat_rate_service.CURRENCY, on_date)
        )
        credits_base, advances_base = self.credit_ledger.split_on(on_date)

        return Snapshot(
            on=on_date,
            cash=sum((line.balance_base for line in accounts), Decimal("0")),
            holdings=sum(
                (h.value_base for h in holding_lines if h.value_base is not None), Decimal("0")
            ),
            physical=sum(
                (p.value_base for p in physical_lines if p.value_base is not None), Decimal("0")
            ),
            credits=credits_base,
            advances=advances_base,
            liabilities=liabilities,
            accounts=accounts,
            holding_lines=holding_lines,
            physical_lines=physical_lines,
        )

    def tax_position_on(self, on_date: date_) -> tuple[Decimal, Decimal]:
        """(debt, credit) in base currency, the two halves of `liabilities`."""
        if self.ledger.is_empty():
            return Decimal("0"), Decimal("0")
        position = flat_rate_service.tax_position(self.ledger, on_date)
        rate = self.rate_on(flat_rate_service.CURRENCY, on_date)
        return position.debt * rate, position.credit * rate
