"""
Create a demo user with history since January 2025: `python -m app.seed_demo [--reset]`.

For local use only (it refuses to run when ENVIRONMENT=production). Everything is
written straight through the ORM and the same service helpers the routers use, so
the data obeys the app's own rules: frozen exchange rates, transfers paired with
their counterpart, buys/sells with their cash leg, "Varie" never needed.

Prices and rates are the *real* historical ones, fetched through the normal cache
services. Inventing them would poison the shared `asset_prices` / `exchange_rates`
tables, which every user (the owner's real account included) reads from. So this
needs network access, and a failed fetch aborts the whole run before anything is
committed.

The demo user is a graphic designer, employed until May 2025, who then opened a P.IVA
forfettaria in June 2025: the salary stops, the TFR arrives, the income becomes invoices,
a share of each goes to a tax account and the F24s already due are paid from it (see
`Seeder.flat_rate`). The first year is lean: the ETF plan and the transfers to savings
pause, and the savings account tops up the current account until the invoices grow.

The random generator is seeded: the same day gives the same spending, which makes the
demo reproducible. `--reset` erases the demo user first (same erasure as GDPR art. 17).
"""

import argparse
import calendar
import os
import random
import sys
from collections import defaultdict
from datetime import UTC, datetime, time, timedelta
from datetime import date as date_
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import (
    Account,
    Asset,
    AssetTransaction,
    Category,
    FlatRateProvisionSource,
    FlatRateYear,
    Invoice,
    PhysicalAsset,
    PhysicalAssetMovement,
    PhysicalAssetValuation,
    SavingsAllocation,
    SavingsGoal,
    SavingsGoalSource,
    TaxPayment,
    Transaction,
    User,
    VehicleDeadline,
)
from app.services import asset_prices
from app.services import credits as credits_service
from app.services import flat_rate as flat_rate_service
from app.services.exchange_rates import get_rate, get_rate_history
from app.services.periods import add_months, month_start
from app.services.physical_assets import METAL_SYMBOLS, TROY_OUNCE_GRAMS, metal_asset
from app.services.transfers import create_cash_leg, create_linked_transfer
from app.services.user_data import erase_user

DEMO_EMAIL = "demo@example.com"
# Known on purpose: this account only ever exists in a local database.
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "DemoPass2026!")
BASE_CURRENCY = "EUR"
# CoinGecko's free API refuses history older than a year: keep a margin.
CRYPTO_HISTORY_DAYS = 355
# Fixed, not relative to today: the story (a job, then the P.IVA) has dates of its own.
HISTORY_START = date_(2025, 1, 1)

CENT = Decimal("0.01")


def money(value: float | str | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


# ---------------------------------------------------------------------------
# Categories: (parent, necessity level, [(child, level overriding the parent's)])
# ---------------------------------------------------------------------------

EXPENSE_TREE: list[tuple[str, str, list[tuple[str, str | None]]]] = [
    (
        "Casa",
        "primary",
        [
            ("Affitto", None),
            ("Luce e gas", None),
            ("Internet e telefono", None),
            ("Spese condominiali", None),
        ],
    ),
    (
        "Alimentari",
        "primary",
        [("Spesa", None), ("Ristoranti e bar", "discretionary"), ("Delivery", "discretionary")],
    ),
    (
        "Trasporti",
        "primary",
        [
            ("Carburante", None),
            ("Assicurazione veicoli", None),
            ("Bollo veicoli", None),
            ("Manutenzione veicoli", None),
            ("Treni e mezzi", "useful"),
        ],
    ),
    ("Salute", "primary", [("Farmacia", None), ("Visite mediche", None)]),
    (
        "Lavoro",
        "primary",
        [("Software e abbonamenti", None), ("Attrezzatura", "useful"), ("Commercialista", None)],
    ),
    (
        "Svago",
        "discretionary",
        [("Streaming e abbonamenti", None), ("Cinema e eventi", None), ("Libri e hobby", None)],
    ),
    (
        "Shopping",
        "discretionary",
        [("Abbigliamento", "useful"), ("Elettronica", None), ("Regali", None)],
    ),
    ("Benessere", "useful", [("Palestra", None), ("Cura della persona", None)]),
    ("Viaggi", "discretionary", [("Voli", None), ("Alloggi", None)]),
    # Where the F24s land: on the cash basis a tax is spend when it's paid.
    ("Tasse", "primary", []),
]
INCOME_CATEGORIES = ["Stipendio", "Fatture", "Interessi", "Dividendi", "Rimborsi"]
TRANSFER_CATEGORIES = [
    "Risparmio",
    "Investimenti",
    "Prelievo contanti",
    "Ricarica conti",
    "Accantonamento tasse",
]

# ---------------------------------------------------------------------------
# P.IVA forfettaria: a graphic designer who quit their job and opened it here
# ---------------------------------------------------------------------------

ACTIVITY_START = date_(2025, 6, 3)
# Small local clients at first, then a monthly retainer and bigger projects.
FIRST_CLIENTS = ["Panificio Rinaldi", "B&B Le Rondini", "Studio Dentistico Galli"]
RETAINER_CLIENT = "Rossi Digital Srl"
PROJECT_CLIENTS = ["Studio Bianchi Architetti", "Ferretti Comunicazione", "Agenzia Lumen"]
# Monthly fees grow by this much from the first month: ~900 € in June 2025, ~5,500 € by
# late 2026. That growth is the point: the 2026 advances, computed on a small 2025, cover
# a fraction of 2026's taxes, and the June 2027 balance shows what is left.
FIRST_MONTH_FEES = 900
MONTHLY_GROWTH = 280
# Above this a month's work is split between the retainer and a project.
SPLIT_ABOVE = 2000
# A bollo debit due this close is shown as authorised on the AdE portal
# (scheduled); one further off is left for the user to arrange.
SCHEDULE_BOLLO_WITHIN = timedelta(days=30)

# Before the P.IVA: an employee, paid on the 27th; the last salary is May's.
EMPLOYER = "Studio Grafico Verdi Srl"
MONTHLY_SALARY = 2380
LAST_SALARY = (2025, 5)
# The lean first year, as (first, last) months: the ETF plan stops with the salary and
# restarts once the invoices cover the month; the transfers to savings wait longer.
PAC_PAUSED = ((2025, 6), (2026, 4))
# The monthly plan on Directa: the giroconto lands on the 4th, the ETF is bought on
# the 5th. The PAC goal's product says the same, so its months read as done.
PAC_PRODUCT = "VWCE.DE"
PAC_AMOUNT = Decimal(285)
PAC_DAY = 5
SAVINGS_PAUSED = ((2025, 6), (2026, 6))
MONTH_NAMES = [
    "",
    "gennaio",
    "febbraio",
    "marzo",
    "aprile",
    "maggio",
    "giugno",
    "luglio",
    "agosto",
    "settembre",
    "ottobre",
    "novembre",
    "dicembre",
]

# Vehicle deadlines: how often each comes back, where its expense is filed, its label.
DEADLINE_EVERY_MONTHS = {"insurance": 12, "road_tax": 12, "service": 12, "inspection": 24}
DEADLINE_CATEGORY = {
    "insurance": "Assicurazione veicoli",
    "road_tax": "Bollo veicoli",
    "service": "Manutenzione veicoli",
    "inspection": "Manutenzione veicoli",
}
DEADLINE_LABEL = {
    "insurance": "Assicurazione",
    "road_tax": "Bollo",
    "service": "Tagliando",
    "inspection": "Revisione",
}


def paused(window: tuple[tuple[int, int], tuple[int, int]], year: int, month: int) -> bool:
    return window[0] <= (year, month) <= window[1]


def create_categories(db: Session, user: User) -> dict[str, Category]:
    by_name: dict[str, Category] = {}

    def add(name: str, type_: str, parent: Category | None = None, **extra: object) -> None:
        category = Category(
            user_id=user.id,
            name=name,
            type=type_,
            parent_id=parent.id if parent else None,
            **extra,
        )
        db.add(category)
        db.flush()
        by_name[name] = category

    for parent_name, level, children in EXPENSE_TREE:
        add(parent_name, "expense", necessity_level=level)
        for child_name, child_level in children:
            # Left NULL when it matches the parent: that is what exercises inheritance.
            add(child_name, "expense", by_name[parent_name], necessity_level=child_level)
    for name in INCOME_CATEGORIES:
        add(name, "income", excluded_from_income_base=(name == "Rimborsi"))
    for name in TRANSFER_CATEGORIES:
        add(name, "transfer")
    return by_name


# ---------------------------------------------------------------------------
# The generator
# ---------------------------------------------------------------------------


class Seeder:
    def __init__(self, db: Session, user: User, today: date_) -> None:
        self.db = db
        self.user = user
        self.today = today
        self.rng = random.Random(2026)
        if today < add_months(HISTORY_START, 2):
            sys.exit(f"The demo's story starts on {HISTORY_START}: today is too early for it.")
        self.start = HISTORY_START
        # The first crypto buy: as far back as CoinGecko's free history reaches. Until
        # then the exchange account holds dollars (stablecoins) and nothing else.
        self.crypto_start = max(self.start, today - timedelta(days=CRYPTO_HISTORY_DAYS))
        self.cat: dict[str, Category] = {}
        self.acc: dict[str, Account] = {}
        self.assets: dict[str, Asset] = {}
        self.price_history: dict[str, dict[date_, Decimal]] = {}
        # (day, signed quantity) per symbol: what was held on a given day (dividends).
        self.trades: dict[str, list[tuple[date_, Decimal]]] = defaultdict(list)

    # -- small helpers ------------------------------------------------------

    def months(self) -> list[tuple[int, int]]:
        out = []
        year, month = self.start.year, self.start.month
        while date_(year, month, 1) <= self.today:
            out.append((year, month))
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return out

    def business_day(self, day: date_) -> date_:
        """A bank moves money on working days: weekends slide back to Friday."""
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        return day

    def on(self, year: int, month: int, day: int) -> date_ | None:
        """That day of the month, clamped to the month, or None if it is still ahead."""
        day = min(day, calendar.monthrange(year, month)[1])
        result = self.business_day(date_(year, month, day))
        return result if self.start <= result <= self.today else None

    def random_day(self, year: int, month: int) -> date_ | None:
        last = calendar.monthrange(year, month)[1]
        result = date_(year, month, self.rng.randint(1, last))
        return result if self.start <= result <= self.today else None

    def amount(self, low: float, high: float) -> Decimal:
        return money(self.rng.uniform(low, high))

    def held_on(self, symbol: str, day: date_) -> Decimal:
        return sum((q for d, q in self.trades[symbol] if d <= day), Decimal(0))

    # -- writers ------------------------------------------------------------

    def spend(
        self, account: str, day: date_ | None, value: Decimal, category: str, desc: str
    ) -> Transaction | None:
        if day is None:
            return None
        return self._tx(account, day, -value, category, desc, "expense")

    def give_back(
        self,
        account: str,
        day: date_ | None,
        value: Decimal,
        purchase: Transaction | None,
        category: str,
        desc: str,
    ) -> None:
        """
        A return (reso) on the user's own purchase: an expense with a *positive* amount
        in the purchase's category, so it lowers that month's spend instead of reading
        as income (services/refunds.py).
        """
        if day is None or purchase is None:
            return
        self.db.flush()  # the purchase needs its id
        self._tx(account, day, value, category, desc, "expense", refunds_transaction_id=purchase.id)

    def earn(self, account: str, day: date_ | None, value: Decimal, category: str, desc: str):
        if day is None:
            return
        self._tx(account, day, value, category, desc, "income")

    def _tx(
        self,
        account: str,
        day: date_,
        signed: Decimal,
        category: str,
        desc: str,
        type_: str,
        **extra: object,
    ) -> Transaction:
        acct = self.acc[account]
        rate = get_rate(self.db, acct.currency, BASE_CURRENCY, day)
        tx = Transaction(
            account_id=acct.id,
            category_id=self.cat[category].id,
            amount=signed,
            currency=acct.currency,
            amount_base_currency=signed * rate,
            exchange_rate=rate,
            date=day,
            description=desc,
            type=type_,
            source="manual",
            **extra,
        )
        self.db.add(tx)
        return tx

    def front(
        self,
        account: str,
        day: date_ | None,
        total: Decimal,
        lent: Decimal,
        category: str,
        desc: str,
        repayments: list[tuple[int, Decimal, str]],
        *,
        excess: Decimal | None = None,
        write_off_rest: bool = False,
        advances: tuple[Transaction | None, ...] = (),
    ) -> Transaction | None:
        """
        Pay for a group (the user's own share is total − lent), then the friends pay
        back: (days later, amount, description). A repayment still ahead of today is left
        out, so a recent one shows as an open credit.

        Real repayments are rarely exact: `excess` is what the *last* one handed over
        above the credit (counted as income), and `write_off_rest` closes what the last
        one left open as the user's own spend (credits.close_shortfall).
        """
        if day is None:
            return None
        expense = self._tx(account, day, -total, category, desc, "expense", lent_amount=lent)
        self.db.flush()
        # Money the friends handed over before the spend (credits.settle_advances).
        received = [a.id for a in advances if a is not None]
        if received:
            credits_service.settle_advances(self.db, self.user, expense, received)
        for index, (after, value, who) in enumerate(repayments):
            paid = day + timedelta(days=after)
            if paid > self.today:
                continue
            last = index == len(repayments) - 1
            extra = excess if last else None
            repayment = self._tx(
                account, paid, value, "Rimborsi", who, "income", repayment_excess=extra
            )
            credits_service.set_links(
                self.db, repayment, [(expense.id, value - (extra or Decimal("0")))]
            )
            if last and write_off_rest:
                credits_service.close_shortfall(
                    self.db, self.user, repayment, category_id=self.cat[category].id
                )
        return expense

    def advance(
        self, account: str, day: date_ | None, value: Decimal, who: str
    ) -> Transaction | None:
        """Money handed over for a spend fronted for them that isn't made yet."""
        if day is None:
            return None
        return self._tx(account, day, value, "Rimborsi", who, "income", awaiting_credit=True)

    def repay_together(
        self,
        account: str,
        day: date_ | None,
        who: str,
        credits: list[tuple[Transaction | None, Decimal]],
    ) -> None:
        """One bank movement paying back several credits at once: (expense, amount)."""
        links = [(expense.id, value) for expense, value in credits if expense is not None]
        if day is None or day > self.today or not links:
            return
        total = sum((value for _, value in links), Decimal("0"))
        repayment = self._tx(account, day, total, "Rimborsi", who, "income")
        credits_service.set_links(self.db, repayment, links)

    def transfer(self, src: str, dst: str, day: date_ | None, value: Decimal, desc: str, cat: str):
        if day is None:
            return
        create_linked_transfer(
            self.db,
            self.user,
            from_account=self.acc[src],
            to_account=self.acc[dst],
            amount=value,
            on_date=day,
            description=desc,
            category_id=self.cat[cat].id,
        )

    def open_account(
        self, key: str, name: str, type_: str, currency: str, opening: Decimal
    ) -> None:
        account = Account(user_id=self.user.id, name=name, type=type_, currency=currency)
        self.db.add(account)
        self.db.flush()
        self.acc[key] = account
        if opening:
            # Same shape as POST /accounts: an opening balance is a `transfer` with no category.
            rate = get_rate(self.db, currency, BASE_CURRENCY, self.start)
            self.db.add(
                Transaction(
                    account_id=account.id,
                    category_id=None,
                    amount=opening,
                    currency=currency,
                    amount_base_currency=opening * rate,
                    exchange_rate=rate,
                    date=self.start,
                    description="Saldo iniziale",
                    type="transfer",
                    source="manual",
                )
            )

    # -- investments --------------------------------------------------------

    def load_market_data(self, symbols: dict[str, str]) -> None:
        """Pull real price history for every symbol, plus USD/EUR, into the shared caches."""
        window_start = self.start - timedelta(days=10)
        get_rate_history(self.db, "USD", BASE_CURRENCY, window_start, self.today)
        for symbol, asset_type in symbols.items():
            asset = asset_prices.find_or_create_asset(self.db, symbol, asset_type)
            self.assets[symbol] = asset
            # CoinGecko's free tier serves the last 365 days only: crypto starts later.
            first = self.crypto_start if asset_type == "crypto" else window_start
            history = asset_prices.get_price_history(self.db, asset, first, self.today)
            if not history:
                sys.exit(f"No price history available for {symbol}.")
            self.price_history[symbol] = history
            # Today's quote is what holdings are valued at.
            asset_prices.get_price(self.db, asset, self.today)

    def price_on(self, symbol: str, day: date_) -> Decimal:
        history = self.price_history[symbol]
        for back in range(8):  # weekends and holidays have no close: take the last one
            found = history.get(day - timedelta(days=back))
            if found is not None:
                return found
        sys.exit(f"No price for {symbol} around {day}.")

    def trade(
        self,
        account: str,
        symbol: str,
        day: date_ | None,
        kind: str,
        *,
        budget: Decimal | None = None,
        quantity: Decimal | None = None,
        fee: Decimal = Decimal("0"),
        fee_pct: Decimal | None = None,
        decimals: int = 0,
    ) -> None:
        """Buy for roughly `budget` (whole units unless `decimals`) or move `quantity`."""
        if day is None:
            return
        acct = self.acc[account]
        asset = self.assets[symbol]
        price = self.price_on(symbol, day)
        if quantity is None:
            assert budget is not None
            step = Decimal(1).scaleb(-decimals)
            quantity = (budget / price).quantize(step, rounding=ROUND_DOWN)
        if quantity <= 0:
            sys.exit(f"Budget too small to buy any {symbol} on {day}.")
        gross = quantity * price
        if fee_pct is not None:
            fee = (gross * fee_pct).quantize(CENT)
        total = gross + fee if kind == "buy" else gross - fee

        rate = get_rate(self.db, asset.currency, BASE_CURRENCY, day)
        cash = create_cash_leg(
            self.db,
            account=acct,
            amount=-total if kind == "buy" else total,
            currency=asset.currency,
            rate=rate,
            on_date=day,
            description=f"{'Acquisto' if kind == 'buy' else 'Vendita'} {symbol}",
            category_id=self.cat["Investimenti"].id,
        )
        self.trades[symbol].append((day, quantity if kind == "buy" else -quantity))
        self.db.add(
            AssetTransaction(
                account_id=acct.id,
                asset_id=asset.id,
                transaction_id=cash.id,
                type=kind,
                quantity=quantity,
                price=price,
                fee=fee,
                amount_base_currency=total * rate,
                exchange_rate=rate,
                date=day,
            )
        )

    # -- the story ----------------------------------------------------------

    def build(self) -> None:
        self.cat = create_categories(self.db, self.user)

        # Several current accounts on purpose: the bank where the salary (later the
        # invoices) lands, a card for daily spending, and one for the fixed costs of the house.
        self.open_account("intesa", "Intesa Sanpaolo", "checking", "EUR", money(7000))
        self.open_account("revolut", "Revolut", "checking", "EUR", money(700))
        self.open_account("n26", "N26 Casa", "checking", "EUR", money(500))
        self.open_account("deposito", "Conto Deposito", "savings", "EUR", money(12000))
        self.open_account("auto", "Salvadanaio Auto", "savings", "EUR", money(1200))
        self.open_account("contanti", "Contanti", "cash", "EUR", money(120))
        self.open_account("directa", "Directa", "investment", "EUR", money(5000))
        self.open_account("ibkr", "Interactive Brokers", "investment", "USD", money(10500))
        self.open_account("binance", "Binance", "crypto_wallet", "USD", money(3500))
        self.db.flush()

        self.load_market_data(
            {
                "VWCE.DE": "etf",
                "EUNL.DE": "etf",
                "ENI.MI": "stock",
                "AAPL": "stock",
                "MSFT": "stock",
                "KO": "stock",
                "NVDA": "stock",
                "BTC": "crypto",
                "ETH": "crypto",
                "SOL": "crypto",
            }
        )

        for year, month in self.months():
            self.month_of_current_accounts(year, month)
        self.one_offs()
        self.investments()
        self.physical_assets()
        self.goals()
        # Last: it draws from the same random generator, and going after everything else
        # leaves the spending above identical to what it was before the P.IVA existed.
        self.flat_rate()

    def month_of_current_accounts(self, year: int, month: int) -> None:
        on, rng = self.on, self.rng
        freelance = (year, month) > LAST_SALARY
        saving = not paused(SAVINGS_PAUSED, year, month)

        # The salary until May 2025; after that the income is invoices (see `flat_rate`).
        if not freelance:
            self.earn(
                "intesa",
                on(year, month, 27),
                money(MONTHLY_SALARY),
                "Stipendio",
                f"Stipendio {MONTH_NAMES[month]} — {EMPLOYER}",
            )
        else:
            self.spend(
                "intesa",
                on(year, month, 14),
                money("61.49"),
                "Software e abbonamenti",
                "Adobe Creative Cloud",
            )
            if month % 3 == 0 and (year, month) >= (2025, 9):
                self.spend(
                    "intesa",
                    on(year, month, 15),
                    money(120),
                    "Commercialista",
                    "Commercialista — quota trimestrale",
                )

        # Moving money between own accounts
        self.transfer(
            "intesa", "n26", on(year, month, 1), money(930), "Ricarica N26", "Ricarica conti"
        )
        self.transfer(
            "intesa",
            "revolut",
            on(year, month, 2),
            money(500),
            "Ricarica Revolut",
            "Ricarica conti",
        )
        self.transfer(
            "intesa",
            "revolut",
            on(year, month, 16),
            money(350),
            "Ricarica Revolut",
            "Ricarica conti",
        )
        if saving:
            self.transfer(
                "intesa",
                "deposito",
                on(year, month, 28),
                money(300),
                "Accantonamento mensile",
                "Risparmio",
            )
            self.transfer(
                "intesa", "auto", on(year, month, 28), money(150), "Salvadanaio auto", "Risparmio"
            )
        if not paused(PAC_PAUSED, year, month):
            self.transfer(
                "intesa", "directa", on(year, month, 4), money(300), "PAC mensile", "Investimenti"
            )
        self.transfer(
            "revolut",
            "contanti",
            on(year, month, 12),
            money(60),
            "Prelievo bancomat",
            "Prelievo contanti",
        )

        # Fixed costs from the house account
        self.spend("n26", on(year, month, 3), money(780), "Affitto", "Affitto")
        self.spend("n26", on(year, month, 10), money("27.90"), "Internet e telefono", "Fibra casa")
        self.spend(
            "n26", on(year, month, 20), money("9.99"), "Internet e telefono", "Ricarica mobile"
        )
        gas = {
            4: 55,
            5: 38,
            6: 22,
            7: 18,
            8: 17,
            9: 24,
            10: 40,
            11: 62,
            12: 85,
            1: 90,
            2: 75,
            3: 60,
        }
        self.spend(
            "n26", on(year, month, 21), money(gas[month] + rng.uniform(-3, 3)), "Luce e gas", "Gas"
        )
        if month % 2 == 0:
            self.spend(
                "n26", on(year, month, 18), self.amount(68, 96), "Luce e gas", "Energia elettrica"
            )
        if month % 3 == 1:
            self.spend(
                "n26", on(year, month, 8), money(60), "Spese condominiali", "Quota condominio"
            )

        # Subscriptions and habits
        self.spend(
            "revolut", on(year, month, 8), money("13.99"), "Streaming e abbonamenti", "Netflix"
        )
        self.spend(
            "revolut", on(year, month, 12), money("10.99"), "Streaming e abbonamenti", "Spotify"
        )
        self.spend(
            "revolut", on(year, month, 15), money("2.99"), "Streaming e abbonamenti", "iCloud"
        )
        self.spend("intesa", on(year, month, 5), money(39), "Palestra", "Abbonamento palestra")

        # Daily life: random days, random places, amounts in a plausible range
        shops = ["Esselunga", "Coop", "Conad", "Lidl", "Carrefour Express"]
        for _ in range(rng.randint(8, 10)):
            self.spend(
                "revolut",
                self.random_day(year, month),
                self.amount(14, 58),
                "Spesa",
                rng.choice(shops),
            )
        places = [
            "Pizzeria Da Mario",
            "Trattoria del Borgo",
            "Aperitivo",
            "Sushi",
            "Osteria",
            "Bar Centrale",
        ]
        for _ in range(rng.randint(3, 5)):
            self.spend(
                "revolut",
                self.random_day(year, month),
                self.amount(18, 62),
                "Ristoranti e bar",
                rng.choice(places),
            )
        for _ in range(rng.randint(1, 3)):
            self.spend(
                "revolut",
                self.random_day(year, month),
                self.amount(15, 28),
                "Delivery",
                rng.choice(["Glovo", "Deliveroo"]),
            )
        for _ in range(rng.randint(2, 3)):
            self.spend(
                "intesa",
                self.random_day(year, month),
                self.amount(42, 66),
                "Carburante",
                "Eni Station",
            )
        for _ in range(2):
            self.spend(
                "revolut",
                self.random_day(year, month),
                self.amount(8, 36),
                "Treni e mezzi",
                rng.choice(["Trenitalia", "Italo", "ATM Milano"]),
            )
        self.spend(
            "revolut", self.random_day(year, month), self.amount(8, 30), "Farmacia", "Farmacia"
        )
        self.spend(
            "revolut",
            self.random_day(year, month),
            self.amount(30, 110),
            "Abbigliamento",
            rng.choice(["Zara", "H&M", "Decathlon", "Uniqlo"]),
        )
        for _ in range(rng.randint(1, 2)):
            self.spend(
                "revolut",
                self.random_day(year, month),
                self.amount(10, 30),
                "Cinema e eventi",
                rng.choice(["Cinema", "Concerto", "Teatro"]),
            )
        self.spend(
            "revolut",
            self.random_day(year, month),
            self.amount(15, 35),
            "Libri e hobby",
            rng.choice(["Libreria", "Amazon Libri", "Mondadori"]),
        )
        self.spend(
            "intesa",
            self.random_day(year, month),
            self.amount(20, 40),
            "Cura della persona",
            "Parrucchiere",
        )
        for _ in range(3):
            self.spend(
                "contanti",
                self.random_day(year, month),
                self.amount(2, 16),
                "Ristoranti e bar",
                rng.choice(["Caffè", "Panino", "Gelato"]),
            )
        self.spend(
            "contanti",
            self.random_day(year, month),
            self.amount(8, 25),
            "Spesa",
            "Mercato rionale",
        )

    def one_offs(self) -> None:
        """Things that don't happen every month, on the dates they make sense on."""
        at = self.on

        # 2025, still employed: a few ordinary extras.
        self.spend("intesa", at(2025, 1, 14), money(145), "Abbigliamento", "Saldi invernali")
        self.spend("intesa", at(2025, 3, 11), money(90), "Visite mediche", "Visita dermatologica")
        self.front(
            "revolut",
            at(2025, 3, 22),
            money(240),
            money(180),
            "Ristoranti e bar",
            "Cena di compleanno (pago io per tutti)",
            [
                (1, money(60), "Satispay da Giulia"),
                (2, money(60), "Bonifico da Marco"),
                # Rounded up: the 2 above her share is income, not repayment.
                (6, money(62), "Satispay da Sara"),
            ],
            excess=money(2),
        )
        self.spend("revolut", at(2025, 5, 17), money(60), "Regali", "Regalo compleanno")

        # June–July 2025: the job ends, the P.IVA opens.
        self.earn(
            "intesa",
            at(2025, 6, 10),
            money(2400),
            "Stipendio",
            f"Competenze di fine rapporto — {EMPLOYER}",
        )
        self.earn("intesa", at(2025, 7, 10), money(7400), "Stipendio", f"TFR — {EMPLOYER}")
        self.spend(
            "intesa",
            at(2025, 6, 4),
            money(250),
            "Commercialista",
            "Commercialista — apertura P.IVA",
        )
        self.spend(
            "intesa", at(2025, 6, 16), money(1349), "Attrezzatura", "MacBook Air per il lavoro"
        )
        self.spend(
            "intesa",
            at(2025, 7, 2),
            money(96),
            "Software e abbonamenti",
            "Dominio e hosting portfolio",
        )
        # A cheap holiday in the lean year.
        self.spend("revolut", at(2025, 8, 4), money(180), "Voli", "Volo Ryanair")
        self.spend("revolut", at(2025, 8, 9), money(320), "Alloggi", "Booking.com")
        self.spend("intesa", at(2025, 9, 16), money(120), "Visite mediche", "Visita oculistica")
        self.front(
            "revolut",
            at(2025, 9, 26),
            money(180),
            money(120),
            "Cinema e eventi",
            "Biglietti concerto (3)",
            # Sara sent 55 and nobody chased the 5: written off as the user's spend.
            [(3, money(60), "Satispay da Luca"), (11, money(55), "Satispay da Sara")],
            write_off_rest=True,
        )
        # The savings account carries the months the invoices don't yet cover.
        for day, value in [
            ((2025, 10, 6), 2000),
            ((2025, 12, 5), 2000),
            ((2026, 2, 6), 2000),
            ((2026, 4, 7), 1500),
        ]:
            self.transfer(
                "deposito", "intesa", at(*day), money(value), "Prelievo dai risparmi", "Risparmio"
            )
        # Marco settles two things at once with one bank transfer: one row, two credits.
        pizza = self.front(
            "revolut",
            at(2026, 2, 7),
            money(54),
            money(18),
            "Ristoranti e bar",
            "Pizza (pago anche per Marco)",
            [],
        )
        train = self.front(
            "revolut",
            at(2026, 2, 20),
            money(68),
            money(34),
            "Treni e mezzi",
            "Biglietti treno Roma (anche Marco)",
            [],
        )
        self.repay_together(
            "revolut",
            at(2026, 3, 2),
            "Bonifico da Marco (pizza + treno)",
            [(pizza, money(18)), (train, money(34))],
        )
        # Two sizes ordered, one sent back: the return lowers November's clothes spend.
        zalando = self.spend(
            "revolut", at(2025, 10, 29), money(128), "Abbigliamento", "Ordine Zalando"
        )
        self.give_back(
            "revolut", at(2025, 11, 7), money(64), zalando, "Abbigliamento", "Reso Zalando"
        )
        self.spend("revolut", at(2025, 12, 13), money(285), "Regali", "Regali di Natale")

        # 2026: the work grows.
        self.spend("revolut", at(2026, 1, 10), money(120), "Abbigliamento", "Saldi invernali")
        self.spend("intesa", at(2026, 3, 18), money(160), "Visite mediche", "Dentista — pulizia")
        self.spend("intesa", at(2026, 4, 14), money(389), "Attrezzatura", 'Monitor 27" 4K')
        self.spend(
            "intesa",
            at(2026, 6, 12),
            money(450),
            "Commercialista",
            "Commercialista — dichiarazione dei redditi",
        )
        self.spend(
            "intesa",
            at(2026, 7, 2),
            money(96),
            "Software e abbonamenti",
            "Dominio e hosting portfolio",
        )
        # The summer holiday, partly out of the savings account; the house is shared.
        self.transfer(
            "deposito", "revolut", at(2026, 7, 13), money(1200), "Risparmi per vacanza", "Risparmio"
        )
        self.spend("revolut", at(2026, 7, 14), money(340), "Voli", "Volo ITA Airways")
        self.front(
            "revolut",
            at(2026, 7, 20),
            money(1360),
            money(680),
            "Alloggi",
            "Casa vacanze in Puglia (metà a Giulia e Marco)",
            [(4, money(340), "Bonifico da Giulia"), (30, money(340), "Bonifico da Marco")],
        )
        self.spend("revolut", at(2026, 9, 21), money(229), "Elettronica", "Cuffie wireless")
        self.spend("revolut", at(2026, 9, 30), money(60), "Regali", "Regalo compleanno")
        self.spend(
            "intesa", at(2026, 11, 27), money(699), "Elettronica", "Smartphone (Black Friday)"
        )
        amazon = self.spend(
            "revolut", at(2026, 10, 30), money(96), "Elettronica", "Ordine Amazon (2 articoli)"
        )
        self.give_back(
            "revolut", at(2026, 11, 9), money(48), amazon, "Elettronica", "Reso Amazon"
        )
        # Giulia pays for her theatre ticket before it is bought: an advance,
        # then a repayment dated before its expense.
        giulia = self.advance(
            "revolut", at(2026, 11, 27), money(45), "Satispay da Giulia (teatro)"
        )
        self.front(
            "revolut",
            at(2026, 12, 2),
            money(90),
            money(45),
            "Cinema e eventi",
            "Biglietti teatro (anche per Giulia)",
            [],
            advances=(giulia,),
        )
        # Luca's share of Saturday's dinner, which hasn't happened yet: held for him.
        self.advance("revolut", at(2026, 12, 9), money(30), "Satispay da Luca (cena di sabato)")
        # Recent, only partly paid back: an open credit in net worth.
        self.front(
            "revolut",
            at(2026, 11, 21),
            money(168),
            money(126),
            "Ristoranti e bar",
            "Cena di gruppo (pago io per 4)",
            [(2, money(42), "Satispay da Luca"), (3, money(42), "Satispay da Sara")],
        )

        # Interest on the savings account, credited at month end.
        for year, month in self.months():
            last = date_(year, month, calendar.monthrange(year, month)[1])
            if last <= self.today:
                self.earn("deposito", last, self.amount(9.5, 14.5), "Interessi", "Interessi netti")

    def investments(self) -> None:
        at = self.on
        s = self.start
        first_trading = self.business_day(s + timedelta(days=1))

        # Directa: a lump sum already invested at the start, then a monthly plan (the
        # "PAC ETF" goal's product: VWCE on the 5th) that pauses in the first lean months
        # of the P.IVA. EUNL stays the lump sum the down payment is parked in.
        self.trade(
            "directa", "VWCE.DE", first_trading, "buy", budget=money(2000), fee=money("2.95")
        )
        self.trade(
            "directa", "EUNL.DE", first_trading, "buy", budget=money(1300), fee=money("2.95")
        )
        for year, month in self.months():
            if paused(PAC_PAUSED, year, month):
                continue
            self.trade(
                "directa",
                PAC_PRODUCT,
                at(year, month, PAC_DAY),
                "buy",
                budget=PAC_AMOUNT,
                fee=money("2.95"),
                # Fractional, as a broker's PAC buys: whole shares would spend ~170 of
                # the 285 and every month would read as bought in part.
                decimals=4,
            )
        self.trade(
            "directa", "ENI.MI", at(2025, 2, 6), "buy", budget=money(1100), fee=money("2.95")
        )
        # Partial sale: gives the portfolio a realised result.
        self.trade(
            "directa", "ENI.MI", at(2026, 9, 15), "sell", quantity=Decimal(30), fee=money("2.95")
        )

        # Interactive Brokers: US stocks in dollars.
        usd_day = self.business_day(s + timedelta(days=2))
        self.trade("ibkr", "AAPL", usd_day, "buy", budget=money(3000), fee=money(1))
        self.trade("ibkr", "MSFT", usd_day, "buy", budget=money(3000), fee=money(1))
        self.trade("ibkr", "KO", usd_day, "buy", budget=money(1500), fee=money(1))
        # Bought into the April 2025 sell-off.
        self.trade("ibkr", "NVDA", at(2025, 4, 16), "buy", budget=money(1000), fee=money(1))
        self.trade("ibkr", "AAPL", at(2026, 11, 3), "buy", budget=money(800), fee=money(1))
        self.trade("ibkr", "KO", at(2026, 11, 20), "sell", quantity=Decimal(10), fee=money(1))
        # Coca-Cola's quarterly dividend on the shares held, net of the 15% US withholding.
        for year in range(s.year, self.today.year + 1):
            for month, dom in ((4, 1), (7, 1), (10, 1), (12, 15)):
                paid = at(year, month, dom)
                if paid is None:
                    continue
                shares = self.held_on("KO", paid)
                dividend = (shares * Decimal("0.51") * Decimal("0.85")).quantize(CENT)
                self.earn("ibkr", paid, dividend, "Dividendi", "Dividendo KO (netto)")

        # Binance: crypto, in dollars, bought within the year CoinGecko has prices for.
        def crypto_day(days: int) -> date_ | None:
            day = self.crypto_start + timedelta(days=days)
            return day if day <= self.today else None

        crypto_buys: list[tuple[str, date_ | None, int, int]] = [
            ("BTC", crypto_day(5), 1500, 6),
            ("ETH", crypto_day(5), 800, 6),
            ("SOL", crypto_day(80), 400, 4),
            ("BTC", crypto_day(240), 300, 6),
        ]
        for symbol, day, budget, decimals in crypto_buys:
            self.trade(
                "binance",
                symbol,
                day,
                "buy",
                budget=money(budget),
                fee_pct=Decimal("0.001"),
                decimals=decimals,
            )
        self.trade(
            "binance",
            "ETH",
            crypto_day(340),
            "sell",
            quantity=Decimal("0.05"),
            fee_pct=Decimal("0.001"),
        )

    # -- physical assets ----------------------------------------------------

    def load_metal_spots(self, first_day: date_) -> None:
        """Real COMEX spot history (USD/oz) for the metals, from before the oldest purchase."""
        get_rate_history(self.db, "USD", BASE_CURRENCY, first_day, self.today)
        for metal, symbol in METAL_SYMBOLS.items():
            if metal == "platinum":
                continue
            asset = metal_asset(self.db, metal)
            if asset is None:
                sys.exit(f"The {metal} spot asset is missing: is the database migrated?")
            history = asset_prices.get_price_history(self.db, asset, first_day, self.today)
            if not history:
                sys.exit(f"No spot history available for {metal}.")
            self.price_history[symbol] = history
            asset_prices.get_price(self.db, asset, self.today)

    def metal_price(
        self, metal: str, grams: Decimal, purity: Decimal, day: date_, factor: Decimal
    ) -> Decimal:
        """What `grams` of the alloy cost in EUR: fine content at spot times a dealer factor."""
        spot_usd_per_oz = self.price_on(METAL_SYMBOLS[metal], day)
        usd_to_base = get_rate(self.db, "USD", BASE_CURRENCY, day)
        return money(grams * purity * spot_usd_per_oz / TROY_OUNCE_GRAMS * usd_to_base * factor)

    def add_vehicle(
        self,
        name: str,
        vehicle_type: str,
        bought: date_,
        price: Decimal,
        depreciation: str,
        valuations: list[tuple[date_, Decimal, str]] | None = None,
    ) -> PhysicalAsset:
        # Bought before the history starts, so no cash leg: nothing to pay it from.
        asset = PhysicalAsset(
            user_id=self.user.id,
            kind="vehicle",
            name=name,
            currency=BASE_CURRENCY,
            vehicle_type=vehicle_type,
            depreciation_rate=Decimal(depreciation),
            purchase_date=bought,
            purchase_price=price,
            purchase_price_base_currency=price,
        )
        self.db.add(asset)
        self.db.flush()
        for day, value, notes in valuations or []:
            self.db.add(
                PhysicalAssetValuation(
                    physical_asset_id=asset.id, date=day, value=value, notes=notes
                )
            )
        return asset

    def add_deadline(
        self,
        vehicle: PhysicalAsset,
        kind: str,
        in_days: int,
        amount: Decimal | None = None,
        account: str | None = None,
        past_cost: Decimal | None = None,
    ) -> None:
        """
        The next renewal, relative to today so the reminders stay current, plus the
        occurrences already behind it in the history: done a few days early, each paid
        with an ordinary expense (a deadline is a reminder, not a movement). Past ones
        cost `past_cost`, or a little less than this year's amount.
        """
        due = self.today + timedelta(days=in_days)
        self.db.add(
            VehicleDeadline(
                user_id=self.user.id,
                physical_asset_id=vehicle.id,
                kind=kind,
                due_date=due,
                amount=amount,
                currency=BASE_CURRENCY,
                account_id=self.acc[account].id if account else None,
            )
        )
        cost = past_cost if past_cost is not None else amount
        if cost is None:
            return
        if past_cost is None:
            cost = money(cost * Decimal("0.96"))
        payer = account or "intesa"
        back = 1
        while True:
            past_due = add_months(due, -DEADLINE_EVERY_MONTHS[kind] * back)
            paid = self.business_day(past_due - timedelta(days=4))
            if paid < self.start:
                break
            self.spend(
                payer,
                paid,
                cost,
                DEADLINE_CATEGORY[kind],
                f"{DEADLINE_LABEL[kind]} {vehicle.name}",
            )
            self.db.add(
                VehicleDeadline(
                    user_id=self.user.id,
                    physical_asset_id=vehicle.id,
                    kind=kind,
                    due_date=past_due,
                    amount=cost,
                    currency=BASE_CURRENCY,
                    account_id=self.acc[payer].id,
                    done_on=paid,
                )
            )
            back += 1

    def add_metal(
        self,
        name: str,
        metal: str,
        form: str,
        purity: str,
        movements: list[tuple[str, date_ | None, str, Decimal | None, str | None]],
    ) -> None:
        """
        A position built from (type, day, grams, dealer factor, paid from / collected into).
        A factor of None is a gift: no price, so the cost stays unknown. A day in the future
        (the history ends before the story does) skips the movement.
        """
        fine = Decimal(purity)
        asset = PhysicalAsset(
            user_id=self.user.id,
            kind="metal",
            name=name,
            currency=BASE_CURRENCY,
            metal=metal,
            metal_form=form,
            purity=fine,
        )
        self.db.add(asset)
        self.db.flush()
        for kind, day, grams_text, factor, account in movements:
            if day is None:
                continue
            grams = Decimal(grams_text)
            price = (
                self.metal_price(metal, grams, fine, day, factor) if factor is not None else None
            )
            leg = None
            if account is not None and price is not None:
                verb = "Acquisto" if kind == "buy" else "Vendita"
                leg = create_cash_leg(
                    self.db,
                    account=self.acc[account],
                    amount=-price if kind == "buy" else price,
                    currency=BASE_CURRENCY,
                    rate=Decimal(1),
                    on_date=day,
                    description=f"{verb} {grams_text.replace('.', ',')} g {name}",
                    category_id=self.cat["Investimenti"].id,
                )
            self.db.add(
                PhysicalAssetMovement(
                    physical_asset_id=asset.id,
                    type=kind,
                    date=day,
                    weight_grams=grams,
                    price=price,
                    price_base_currency=price,
                    transaction_id=leg.id if leg else None,
                )
            )

    def physical_assets(self) -> None:
        at = self.on

        def ago(days: int) -> date_:
            return self.business_day(self.start - timedelta(days=days))

        self.load_metal_spots(ago(160))

        # Vehicles bought years ago; the car has had a dealer appraisal since.
        golf = self.add_vehicle(
            "Volkswagen Golf 1.6 TDI",
            "car",
            date_(2021, 9, 18),
            money(16800),
            "0.11",
            [(ago(120), money(9600), "Quotazione concessionario")],
        )
        scooter = self.add_vehicle(
            "Honda SH 350i", "motorcycle", date_(2024, 4, 12), money(5900), "0.10"
        )
        # One renewal close enough to show in the alerts, paid from the current account;
        # the earlier years' renewals are already in the history.
        self.add_deadline(golf, "insurance", 9, money(540), "intesa")
        self.add_deadline(golf, "road_tax", 70, money(198), "intesa", past_cost=money(198))
        self.add_deadline(golf, "service", 150, past_cost=money(340))
        self.add_deadline(scooter, "insurance", 130, money(265), "intesa")
        self.add_deadline(scooter, "road_tax", 100, money(42), "intesa", past_cost=money(42))
        self.add_deadline(scooter, "inspection", 120, money(79), past_cost=money(79))

        # Gold coins: some already owned, two more bought from the savings account.
        self.add_metal(
            "Sterline d'oro",
            "gold",
            "coin",
            "0.9167",
            [
                ("buy", ago(110), "15.96", Decimal("1.06"), None),
                ("buy", at(2025, 2, 21), "7.98", Decimal("1.06"), "deposito"),
                ("buy", at(2026, 10, 22), "7.98", Decimal("1.06"), "deposito"),
            ],
        )
        # Inherited jewellery: weight known, cost unknown (a gift has no price).
        self.add_metal(
            "Gioielli in oro 18 kt",
            "gold",
            "jewelry",
            "0.75",
            [("buy", ago(140), "32.4", None, None)],
        )
        # Silver bars: VAT makes them dear to buy; one sale at roughly melt value, in
        # the lean months after the P.IVA opened.
        self.add_metal(
            "Lingotti d'argento",
            "silver",
            "bullion",
            "0.999",
            [
                ("buy", ago(100), "500", Decimal("1.25"), None),
                ("buy", at(2025, 4, 9), "250", Decimal("1.25"), "intesa"),
                ("sell", at(2025, 10, 13), "100", Decimal("0.97"), "intesa"),
            ],
        )

    def goals(self) -> None:
        emergency = SavingsGoal(
            user_id=self.user.id,
            name="Fondo di emergenza",
            kind="emergency_fund",
            priority=0,
            target_mode="months_of_primary_expenses",
            target_months=Decimal(6),
        )
        # Two dated goals for the pillars view: a car next year, saved on its
        # own savings account, and a down payment in four years parked in part of the
        # MSCI World holding — equity for a four-year horizon, on purpose.
        car = SavingsGoal(
            user_id=self.user.id,
            name="Auto nuova",
            kind="medium_term",
            priority=1,
            target_mode="fixed_amount",
            target_amount=Decimal(8000),
            target_date=add_months(self.today, 14),
        )
        house = SavingsGoal(
            user_id=self.user.id,
            name="Anticipo casa",
            kind="medium_term",
            priority=2,
            target_mode="fixed_amount",
            target_amount=Decimal(30000),
            target_date=add_months(self.today, 48),
        )
        # Pillar 4: the monthly ETF plan as a PAC (its giroconti land on Directa), and
        # the goal that takes whatever is left, on the dollar broker.
        pac = SavingsGoal(
            user_id=self.user.id,
            name="PAC ETF",
            kind="long_term",
            priority=3,
            target_mode="open_ended",
            pac=True,
        )
        long_term = SavingsGoal(
            user_id=self.user.id,
            name="Investimenti a lungo termine",
            kind="long_term",
            priority=4,
            target_mode="open_ended",
        )
        self.db.add_all([emergency, car, house, pac, long_term])
        self.db.flush()
        self.db.add_all(
            [
                SavingsGoalSource(goal_id=emergency.id, account_id=self.acc["deposito"].id),
                SavingsGoalSource(goal_id=car.id, account_id=self.acc["auto"].id),
                SavingsGoalSource(
                    goal_id=house.id,
                    account_id=self.acc["directa"].id,
                    asset_id=self.assets["EUNL.DE"].id,
                ),
                SavingsGoalSource(goal_id=pac.id, account_id=self.acc["directa"].id),
                # Since the start of the history, with the lean months as a pause, so
                # the plan reads every past month as it went.
                SavingsGoalSource(
                    goal_id=pac.id,
                    account_id=self.acc["directa"].id,
                    asset_id=self.assets[PAC_PRODUCT].id,
                    monthly_amount=PAC_AMOUNT,
                    purchase_day=PAC_DAY,
                    paused_since=date_(*PAC_PAUSED[0], 1),
                    resume_on=add_months(date_(*PAC_PAUSED[1], 1), 1),
                    created_at=datetime.combine(self.start, time(), tzinfo=UTC),
                ),
                SavingsGoalSource(goal_id=long_term.id, account_id=self.acc["ibkr"].id),
            ]
        )
        self.count_monthly_savings(
            {
                ("deposito", "Accantonamento mensile"): emergency,
                ("auto", "Salvadanaio auto"): car,
                ("directa", "PAC mensile"): pac,
            }
        )

    def count_monthly_savings(self, goals: dict[tuple[str, str], SavingsGoal]) -> None:
        """
        The monthly giroconti to savings, counted toward their goal as the app counts
        one made by hand (a `savings_allocations` row on the incoming leg): otherwise
        the plan would read every month's PAC as unpaid and offer the money again.
        """
        accounts = {self.acc[key].id: key for key, _ in goals}
        legs = (
            self.db.query(Transaction)
            .filter(
                Transaction.account_id.in_(accounts),
                Transaction.type == "transfer",
                Transaction.counterpart_transaction_id.is_not(None),
                Transaction.amount > 0,
            )
            .all()
        )
        for leg in legs:
            goal = goals.get((accounts[leg.account_id], leg.description or ""))
            if goal is None:
                continue
            self.db.add(
                SavingsAllocation(
                    user_id=self.user.id,
                    goal_id=goal.id,
                    transaction_id=leg.id,
                    period_start=month_start(leg.date),
                    amount_base_currency=leg.amount_base_currency,
                )
            )

    # -- P.IVA forfettaria ---------------------------------------------------

    def flat_rate(self) -> None:
        """
        Invoices since ACTIVITY_START, a "Conto Tasse" that receives the suggested share
        of each collection and pays the F24s, and every F24 already due paid in full.

        The history starts before the P.IVA, so normally every invoice is collected inside
        it and the tax account opens empty. The opening-balance path stays for a history
        that would start later: invoices collected before it have no income movement, and
        the provision they fed is the account's opening balance (minus the F24s paid).
        """
        settings_row = flat_rate_service.get_or_create_settings(self.db, self.user)
        settings_row.activity_start_date = ACTIVITY_START
        for year in range(ACTIVITY_START.year, self.today.year + 1):
            flat_rate_service.get_or_create_year(self.db, self.user, year)

        invoices = self.issue_invoices()
        ledger = flat_rate_service.load_ledger(self.db, self.user)
        payments = self.f24_schedule(ledger)

        def provision(invoice: Invoice) -> Decimal:
            # The app's own suggestion for the issue date: 55% in the first year, the
            # second year's rate until the first declaration, the steady one after it.
            rate = flat_rate_service.provision_rate_on(ledger, invoice.issue_date)
            return money(flat_rate_service.invoice_total(invoice) * rate)

        before = [i for i in invoices if i.collected_on and i.collected_on < self.start]
        within = [i for i in invoices if i.collected_on and i.collected_on >= self.start]
        opening = sum((provision(i) for i in before), Decimal(0)) - sum(
            (Decimal(p.amount) for p in payments if p.paid_on < self.start), Decimal(0)
        )
        if opening < 0:
            sys.exit("The provision before the window doesn't cover the F24s paid in it.")
        self.open_account("tasse", "Conto Tasse", "savings", "EUR", opening)
        self.db.add(FlatRateProvisionSource(user_id=self.user.id, account_id=self.acc["tasse"].id))

        for invoice in within:
            self.transfer(
                "intesa",
                "tasse",
                invoice.collected_on,
                provision(invoice),
                f"Accantonamento tasse fattura {invoice.number}",
                "Accantonamento tasse",
            )
        for payment in payments:
            if payment.status == "scheduled":
                # Nothing moves until the debit is taken: only the account it will hit.
                payment.account_id = self.acc["tasse"].id
            elif payment.paid_on >= self.start:
                amount = -Decimal(payment.amount)
                leg = Transaction(
                    account_id=self.acc["tasse"].id,
                    category_id=self.cat["Tasse"].id,
                    amount=amount,
                    currency=BASE_CURRENCY,
                    amount_base_currency=amount,
                    exchange_rate=Decimal(1),
                    date=payment.paid_on,
                    description="F24 "
                    + flat_rate_service.payment_label(
                        payment.component, payment.kind, payment.fiscal_year
                    ),
                    type="expense",
                    source="manual",
                )
                self.db.add(leg)
                self.db.flush()
                payment.transaction_id = leg.id
                payment.account_id = self.acc["tasse"].id
            self.db.add(payment)
        self.db.flush()

    def issue_invoices(self) -> list[Invoice]:
        """
        One month's work invoiced on its last working day and collected the month after
        (or not yet), each client on its usual days: the retainer client between the 10th
        and the 18th, the others between the 20th and the 28th. Random delays of 2–6
        weeks used to bunch two months' invoices into one and leave the next with none.
        Fees grow month on month; past SPLIT_ABOVE the month is a retainer plus a project
        for another client.
        """
        rivalsa = {
            row.year: Decimal(row.rivalsa_rate)
            for row in self.db.query(FlatRateYear).filter(FlatRateYear.user_id == self.user.id)
        }
        numbers: dict[int, int] = defaultdict(int)
        invoices: list[Invoice] = []
        year, month, index = ACTIVITY_START.year, ACTIVITY_START.month, 0
        while True:
            issued = self.business_day(date_(year, month, calendar.monthrange(year, month)[1]))
            if issued > self.today:
                break
            target = (FIRST_MONTH_FEES + MONTHLY_GROWTH * index) * self.rng.uniform(0.9, 1.1)
            if target <= SPLIT_ABOVE:
                parts = [(FIRST_CLIENTS[index % len(FIRST_CLIENTS)], target)]
            else:
                parts = [
                    (RETAINER_CLIENT, target * 0.45),
                    (PROJECT_CLIENTS[index % len(PROJECT_CLIENTS)], target * 0.55),
                ]
            for client, fee in parts:
                numbers[year] += 1
                amount = money(round(fee / 10) * 10)
                rate = rivalsa[year]
                pay_year, pay_month = (year + 1, 1) if month == 12 else (year, month + 1)
                low, high = (10, 18) if client == RETAINER_CLIENT else (20, 28)
                paid_by_client = self.business_day(
                    date_(pay_year, pay_month, self.rng.randint(low, high))
                )
                collected = paid_by_client if paid_by_client <= self.today else None
                invoice = Invoice(
                    user_id=self.user.id,
                    number=f"{numbers[year]}/{year}",
                    client=client,
                    issue_date=issued,
                    amount=amount,
                    rivalsa_rate=rate,
                    stamp_duty=flat_rate_service.auto_stamp_duty(amount, rate),
                    collected_on=collected,
                )
                if collected is not None and collected >= self.start:
                    # As collecting onto an account does: the income is the invoice's own.
                    total = flat_rate_service.invoice_total(invoice)
                    income = Transaction(
                        account_id=self.acc["intesa"].id,
                        category_id=self.cat["Fatture"].id,
                        amount=total,
                        currency=BASE_CURRENCY,
                        amount_base_currency=total,
                        exchange_rate=Decimal(1),
                        date=collected,
                        description=f"Fattura {invoice.number} — {client}",
                        type="income",
                        source="manual",
                    )
                    self.db.add(income)
                    self.db.flush()
                    invoice.transaction_id = income.id
                    invoice.owns_transaction = True
                self.db.add(invoice)
                invoices.append(invoice)
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
            index += 1
        self.db.flush()
        return invoices

    def f24_schedule(self, ledger: "flat_rate_service.Ledger") -> list[TaxPayment]:
        """
        Every F24 line due by today (30 June and 30 November), paid in full on its working
        day. Computed in order on the ledger itself, since each payment changes the next:
        INPS paid in a year is deducted from that year's tax base.

        The bollo, quarter by quarter: paid on its due date when that has passed, scheduled
        (a direct debit authorised on the portal) when it falls within SCHEDULE_BOLLO_WITHIN.
        """
        payments: list[TaxPayment] = []
        for year in range(ACTIVITY_START.year + 1, self.today.year + 1):
            for due in (date_(year, 6, 30), date_(year, 11, 30)):
                if due > self.today:
                    continue
                for line in flat_rate_service.deadlines(ledger, year, due):
                    owed = line.amount_due - line.amount_paid
                    if line.component == flat_rate_service.STAMP_DUTY_COMPONENT:
                        continue
                    if line.due_date != flat_rate_service.next_business_day(due) or owed <= 0:
                        continue
                    payment = TaxPayment(
                        user_id=self.user.id,
                        paid_on=self.business_day(due),
                        fiscal_year=line.fiscal_year,
                        component=line.component,
                        kind=line.kind,
                        amount=owed,
                    )
                    ledger.payments.append(payment)
                    payments.append(payment)

        quarters = flat_rate_service.stamp_duty_by_quarter(ledger)
        for (year, quarter), owed in sorted(quarters.items()):
            due = flat_rate_service.stamp_duty_due_date(year, quarter, quarters)
            if due > self.today + SCHEDULE_BOLLO_WITHIN:
                continue
            payment = TaxPayment(
                user_id=self.user.id,
                status="paid" if due <= self.today else "scheduled",
                paid_on=due,
                fiscal_year=year,
                component=flat_rate_service.STAMP_DUTY_COMPONENT,
                kind=flat_rate_service.QUARTER_KINDS[quarter - 1],
                amount=owed,
            )
            payments.append(payment)
        return payments

    # -- sanity -------------------------------------------------------------

    def check_balances(self) -> dict[str, tuple[Decimal, Decimal]]:
        """(final balance, lowest running balance) per account; a demo must not be overdrawn."""
        self.db.flush()
        rows = (
            self.db.query(Transaction.account_id, Transaction.date, func.sum(Transaction.amount))
            .filter(
                Transaction.account_id.in_([a.id for a in self.acc.values()]),
                Transaction.deleted_at.is_(None),
            )
            .group_by(Transaction.account_id, Transaction.date)
            .order_by(Transaction.date)
            .all()
        )
        per_account: dict[object, list[tuple[date_, Decimal]]] = defaultdict(list)
        for account_id, day, net in rows:
            per_account[account_id].append((day, Decimal(net)))
        result = {}
        low_on: dict[str, date_ | None] = {}
        for key, account in self.acc.items():
            running, lowest, lowest_day = Decimal(0), Decimal(0), None
            for day, net in per_account[account.id]:
                running += net
                if running < lowest:
                    lowest, lowest_day = running, day
            result[key] = (running, lowest)
            low_on[key] = lowest_day
        overdrawn = {k: v for k, v in result.items() if v[1] < 0}
        if overdrawn:
            detail = ", ".join(f"{k} (low {v[1]} on {low_on[k]})" for k, v in overdrawn.items())
            sys.exit(f"The generated history overdraws: {detail}. Nothing was written.")
        return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Create a demo user with history since January 2025."
    )
    parser.add_argument("--reset", action="store_true", help="erase the demo user first")
    args = parser.parse_args(argv)

    if settings.environment == "production":
        sys.exit("Refusing to seed demo data with ENVIRONMENT=production.")

    with SessionLocal() as db:
        existing = db.query(User).filter(User.email == DEMO_EMAIL).first()
        if existing is not None:
            if not args.reset:
                sys.exit(f"{DEMO_EMAIL} already exists. Use --reset to recreate it.")
            erase_user(db, existing.id)
            db.flush()

        user = User(
            email=DEMO_EMAIL,
            password_hash=hash_password(DEMO_PASSWORD),
            base_currency=BASE_CURRENCY,
            first_name="Demo",
            last_name="Utente",
            date_of_birth=date_(1991, 5, 14),
            work_type="flat_rate",
            approval_status="approved",
            email_verified_at=datetime.now(UTC),
        )
        db.add(user)
        db.flush()

        seeder = Seeder(db, user, date_.today())
        try:
            seeder.build()
            balances = seeder.check_balances()
        except BaseException:
            db.rollback()
            raise
        # The allocation plan is get-or-created on first read: nothing to seed.
        db.commit()
        ledger = flat_rate_service.load_ledger(db, user)
        position = flat_rate_service.tax_position(ledger, seeder.today)
        requirement = flat_rate_service.cash_requirement(ledger, seeder.today)
        invoice_count, payment_count = len(ledger.invoices), len(ledger.payments)

    print(f"Demo user ready: {DEMO_EMAIL} / {DEMO_PASSWORD}")
    print(f"History from {seeder.start} to {seeder.today}")
    for key, (final, lowest) in balances.items():
        account = seeder.acc[key]
        print(f"  {account.name:<22} {account.currency} {final:>12}  (lowest {lowest})")
    print(
        f"P.IVA: {invoice_count} invoices collected, {payment_count} F24 lines paid;"
        f" tax debt {position.debt}, credit {position.credit}, F24s still to pay {requirement}"
    )


if __name__ == "__main__":
    main()
