"""
On-demand reports (`/reports/*`): each one must read the same numbers as the
screen it summarises, in JSON for the printable page and in CSV for a spreadsheet.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.services.reports import transactions as transactions_report

REPORTS = "/api/v1/reports"
TRANSACTIONS = "/api/v1/transactions"


@pytest.fixture
def headers(registered_user: dict) -> dict:
    return registered_user["auth_headers"]


def _account(client: TestClient, headers: dict, name: str, currency: str = "EUR") -> dict:
    response = client.post(
        "/api/v1/accounts",
        json={"name": name, "type": "checking", "currency": currency},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _category(
    client: TestClient, headers: dict, name: str, kind: str = "expense", **extra
) -> dict:
    response = client.post(
        "/api/v1/categories", json={"name": name, "type": kind, **extra}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


def _tx(client: TestClient, headers: dict, account: dict, amount: str, on: str, **extra) -> dict:
    kind = "income" if Decimal(amount) > 0 else "expense"
    response = client.post(
        TRANSACTIONS,
        json={
            "account_id": account["id"],
            "amount": amount,
            "currency": account["currency"],
            "date": on,
            "type": extra.pop("type", kind),
            **extra,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def checking(client: TestClient, headers: dict) -> dict:
    return _account(client, headers, "Conto")


@pytest.fixture
def groceries(client: TestClient, headers: dict) -> dict:
    return _category(client, headers, "Spesa")


@pytest.fixture
def history(client: TestClient, headers: dict, checking: dict, groceries: dict) -> None:
    _tx(client, headers, checking, "2000.00", "2026-09-27", description="Stipendio")
    _tx(client, headers, checking, "-80.50", "2026-10-03", category_id=groceries["id"])
    _tx(client, headers, checking, "1500.00", "2026-10-27", description="Stipendio")
    _tx(client, headers, checking, "-40.00", "2026-10-30", description="=SOMMA(A1:A9)")
    _tx(client, headers, checking, "-10.00", "2026-11-02")


class TestTransactionsReport:
    def test_statement_of_one_account(
        self, client: TestClient, headers: dict, checking: dict, history: None
    ) -> None:
        response = client.get(
            f"{REPORTS}/transactions",
            params={
                "account_id": checking["id"],
                "date_from": "2026-10-01",
                "date_to": "2026-10-31",
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        report = response.json()

        assert report["account_name"] == "Conto"
        assert Decimal(report["opening_balance"]) == Decimal("2000")
        assert [Decimal(r["running_balance"]) for r in report["rows"]] == [
            Decimal("1919.50"),
            Decimal("3419.50"),
            Decimal("3379.50"),
        ]
        # The closing balance counts every movement up to the end of the period.
        assert Decimal(report["closing_balance"]) == Decimal("3379.50")
        assert Decimal(report["total_in_base_currency"]) == Decimal("1500")
        assert Decimal(report["total_out_base_currency"]) == Decimal("-120.50")

    def test_another_filter_drops_the_running_balance(
        self, client: TestClient, headers: dict, checking: dict, groceries: dict, history: None
    ) -> None:
        params = {"account_id": checking["id"], "category_id": groceries["id"]}
        report = client.get(f"{REPORTS}/transactions", params=params, headers=headers).json()
        listed = client.get(TRANSACTIONS, params=params, headers=headers).json()

        assert len(report["rows"]) == listed["meta"]["total_items"] == 1
        assert report["rows"][0]["running_balance"] is None
        assert report["category_name"] == "Spesa"
        # Balances are the account's, whatever the category filter.
        assert Decimal(report["closing_balance"]) == Decimal("3369.50")

    def test_matches_the_list_without_filters(
        self, client: TestClient, headers: dict, checking: dict, history: None
    ) -> None:
        report = client.get(f"{REPORTS}/transactions", headers=headers).json()
        listed = client.get(
            TRANSACTIONS, params={"merge_transfer_legs": True}, headers=headers
        ).json()

        assert len(report["rows"]) == listed["meta"]["total_items"] == 5
        assert [r["date"] for r in report["rows"]] == sorted(r["date"] for r in report["rows"])
        assert report["opening_balance"] is None
        assert all(r["running_balance"] is None for r in report["rows"])

    def test_a_giroconto_is_one_row_naming_the_other_account(
        self, client: TestClient, headers: dict, checking: dict
    ) -> None:
        savings = _account(client, headers, "Risparmi")
        response = client.post(
            f"{TRANSACTIONS}/transfers",
            json={
                "from_account_id": checking["id"],
                "to_account_id": savings["id"],
                "amount": "100",
                "date": "2026-10-05",
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text

        rows = client.get(f"{REPORTS}/transactions", headers=headers).json()["rows"]
        assert len(rows) == 1
        assert rows[0]["account_name"] == "Conto"
        assert rows[0]["counterpart_account_name"] == "Risparmi"

    def test_another_users_account_is_not_found(
        self, client: TestClient, headers: dict
    ) -> None:
        other = client.post(
            "/api/v1/auth/register",
            json={
                "email": "other@example.com",
                "password": "another-password-123",
                "base_currency": "EUR",
                "accept_terms": True,
            },
        )
        assert other.status_code == 201, other.text
        tokens = client.post(
            "/api/v1/auth/login",
            json={"email": "other@example.com", "password": "another-password-123"},
        ).json()
        other_headers = {"Authorization": f"Bearer {tokens['access_token']}"}
        foreign = _account(client, other_headers, "Altrui")
        _tx(client, other_headers, foreign, "-5.00", "2026-10-01")

        response = client.get(
            f"{REPORTS}/transactions", params={"account_id": foreign["id"]}, headers=headers
        )
        assert response.status_code == 404
        assert client.get(f"{REPORTS}/transactions", headers=headers).json()["rows"] == []

    def test_too_many_rows_is_a_422(
        self,
        client: TestClient,
        headers: dict,
        history: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(transactions_report, "MAX_ROWS", 4)
        response = client.get(f"{REPORTS}/transactions", headers=headers)
        assert response.status_code == 422
        assert "narrow" in response.json()["error"]["message"]

    def test_csv(self, client: TestClient, headers: dict, checking: dict, history: None) -> None:
        response = client.get(
            f"{REPORTS}/transactions",
            params={"account_id": checking["id"], "format": "csv"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        assert 'filename="movimenti_inizio_oggi.csv"' in response.headers["content-disposition"]
        assert response.content.startswith(b"\xef\xbb\xbf")

        lines = response.content.decode("utf-8-sig").splitlines()
        assert lines[0].split(";")[-1] == "Saldo"
        groceries_line = lines[2].split(";")
        assert groceries_line[0] == "2026-10-03"
        assert groceries_line[5] == "-80.50".replace(".", ",")
        assert groceries_line[-1] == "1919,50"
        # A description that a spreadsheet would run as a formula is defused.
        assert any(";'=SOMMA(A1:A9);" in line for line in lines)


@pytest.fixture
def october(client: TestClient, headers: dict, checking: dict) -> dict:
    """
    A salary, groceries, a dinner mostly fronted for friends and paid back, and
    a refund from a third party filed under a category kept out of the plan.
    """
    salary = _category(client, headers, "Stipendio", "income")
    refunds = _category(
        client, headers, "Rimborsi assicurazione", "income", excluded_from_income_base=True
    )
    groceries = _category(client, headers, "Spesa", necessity_level="primary")
    going_out = _category(client, headers, "Uscite", necessity_level="discretionary")
    restaurants = client.post(
        "/api/v1/categories",
        json={"name": "Ristoranti", "type": "expense", "parent_id": going_out["id"]},
        headers=headers,
    ).json()

    _tx(client, headers, checking, "2000.00", "2026-10-01", category_id=salary["id"])
    _tx(client, headers, checking, "30.00", "2026-10-02", category_id=refunds["id"])
    _tx(client, headers, checking, "-80.50", "2026-10-03", category_id=groceries["id"])
    dinner = _tx(
        client, headers, checking, "-100.00", "2026-10-10",
        category_id=restaurants["id"], lent_amount="75.00",
    )
    _tx(client, headers, checking, "75.00", "2026-10-12", repays_transaction_id=dinner["id"])
    # September and November: outside the month, inside the year.
    _tx(client, headers, checking, "-10.00", "2026-09-15", category_id=groceries["id"])
    _tx(client, headers, checking, "1800.00", "2026-11-01", category_id=salary["id"])
    return {"groceries": groceries, "restaurants": restaurants}


class TestSummaryReport:
    def test_month(self, client: TestClient, headers: dict, october: dict) -> None:
        response = client.get(
            f"{REPORTS}/summary", params={"period": "month", "date": "2026-10-20"}, headers=headers
        )
        assert response.status_code == 200, response.text
        report = response.json()

        assert (report["period_start"], report["period_end"]) == ("2026-10-01", "2026-10-31")
        assert report["is_partial"] is False
        # The repayment is not income; the excluded refund is income, not the plan's base.
        assert Decimal(report["income_total"]) == Decimal("2030")
        assert Decimal(report["allocation"]["income_total"]) == Decimal("2000")
        # Only the own share of the dinner is spend.
        assert Decimal(report["spend_total"]) == Decimal("105.50")
        assert Decimal(report["savings"]) == Decimal("1894.50")
        assert report["savings_rate"] == 94.7
        assert report["months"] == []

        by_category = {r["category_name"]: r for r in report["expense_by_category"]}
        assert Decimal(by_category["Spesa"]["amount"]) == Decimal("80.50")
        assert Decimal(by_category["Ristoranti"]["amount"]) == Decimal("25")
        assert by_category["Ristoranti"]["parent_name"] == "Uscite"

    def test_month_matches_the_planning_page(
        self, client: TestClient, headers: dict, october: dict
    ) -> None:
        report = client.get(
            f"{REPORTS}/summary", params={"date": "2026-10-20"}, headers=headers
        ).json()
        status = client.get(
            "/api/v1/planning/allocation-status", params={"date": "2026-10-20"}, headers=headers
        ).json()
        assert report["allocation"] == status

        summary = client.get(
            f"{TRANSACTIONS}/summary",
            params={"group_by": "category", "date_from": "2026-10-01", "date_to": "2026-10-31"},
            headers=headers,
        ).json()["data"]
        spend = -sum(Decimal(i["total_amount_base_currency"]) for i in summary
                     if Decimal(i["total_amount_base_currency"]) < 0)
        assert Decimal(report["spend_total"]) == spend

    def test_year(self, client: TestClient, headers: dict, october: dict) -> None:
        report = client.get(
            f"{REPORTS}/summary", params={"period": "year", "date": "2026-03-01"}, headers=headers
        ).json()

        assert (report["period_start"], report["period_end"]) == ("2026-01-01", "2026-12-31")
        months = {m["month"]: m for m in report["months"]}
        assert Decimal(months["2026-09-01"]["spend"]) == Decimal("10")
        assert Decimal(months["2026-10-01"]["savings"]) == Decimal("1894.50")
        assert Decimal(months["2026-11-01"]["income"]) == Decimal("1800")
        assert sum(Decimal(m["spend"]) for m in report["months"]) == Decimal(
            report["spend_total"]
        )

    def test_csv(self, client: TestClient, headers: dict, october: dict) -> None:
        response = client.get(
            f"{REPORTS}/summary",
            params={"date": "2026-10-20", "format": "csv"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert 'filename="riepilogo_2026-10.csv"' in response.headers["content-disposition"]
        lines = response.content.decode("utf-8-sig").splitlines()
        assert lines[0].startswith("Sezione;Voce;Importo")
        assert "Totali;Entrate;2030,00;;" in lines
        assert "Uscite per categoria;Uscite > Ristoranti;25,00;;" in lines
        assert "Entrate per categoria;Rimborsi assicurazione (fuori dal piano);30,00;;" in lines


@pytest.fixture
def quotes(monkeypatch: pytest.MonkeyPatch) -> dict:
    """AAPL quoted in EUR (no rates needed): 100 in October, 120 from 2 November."""
    # Daily, like a provider's series: a date reads the last quote of its own range.
    series: dict = {}
    day = date(2026, 10, 1)
    while day <= date.today():
        series[day] = Decimal("100") if day < date(2026, 11, 2) else Decimal("120")
        day += timedelta(days=1)
    monkeypatch.setattr(
        "app.services.asset_prices._fetch_from_yahoo_finance", lambda symbol: Decimal("125")
    )
    monkeypatch.setattr(
        "app.services.asset_prices._fetch_currency_from_yahoo_finance", lambda symbol: "EUR"
    )
    monkeypatch.setattr(
        "app.services.asset_prices.get_price_history",
        lambda db, asset, start_date, end_date: {
            d: v for d, v in series.items() if start_date <= d <= end_date
        },
    )
    return series


@pytest.fixture
def portfolio(client: TestClient, headers: dict, checking: dict, quotes: dict) -> dict:
    broker = client.post(
        "/api/v1/accounts",
        json={"name": "Broker", "type": "investment", "currency": "EUR"},
        headers=headers,
    ).json()
    restaurants = _category(client, headers, "Ristoranti")
    _tx(client, headers, checking, "1000.00", "2026-10-01")
    response = client.post(
        "/api/v1/portfolio/transactions",
        json={
            "account_id": broker["id"],
            "symbol": "AAPL",
            "asset_type": "stock",
            "type": "buy",
            "quantity": "10",
            "price": "90",
            "date": "2026-10-01",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    _tx(
        client, headers, checking, "-200.00", "2026-11-15",
        category_id=restaurants["id"], lent_amount="50.00",
    )
    return broker


class TestNetWorthReport:
    def test_on_a_past_date(self, client: TestClient, headers: dict, portfolio: dict) -> None:
        response = client.get(
            f"{REPORTS}/net-worth", params={"date": "2026-10-31"}, headers=headers
        )
        assert response.status_code == 200, response.text
        report = response.json()

        # 1000 in, 900 out to the broker; 10 shares at October's 100.
        assert Decimal(report["total_cash_balance"]) == Decimal("100")
        assert Decimal(report["total_holdings_value"]) == Decimal("1000")
        assert Decimal(report["total_net_worth"]) == Decimal("1100")
        assert report["has_unpriced"] is False
        [holding] = report["holdings"]
        assert (holding["symbol"], holding["account_name"]) == ("AAPL", "Broker")
        assert Decimal(holding["price"]) == Decimal("100")
        balances = {a["account_name"]: Decimal(a["balance"]) for a in report["accounts"]}
        assert balances == {"Conto": Decimal("1000"), "Broker": Decimal("-900")}

    def test_credits_and_later_prices(
        self, client: TestClient, headers: dict, portfolio: dict
    ) -> None:
        report = client.get(
            f"{REPORTS}/net-worth", params={"date": "2026-11-20"}, headers=headers
        ).json()

        assert Decimal(report["total_holdings_value"]) == Decimal("1200")
        assert Decimal(report["total_credits_value"]) == Decimal("50")
        # -100 cash + 1200 + 50 fronted for friends.
        assert Decimal(report["total_net_worth"]) == Decimal("1150")

    def test_matches_the_history_chart(
        self, client: TestClient, headers: dict, portfolio: dict
    ) -> None:
        points = client.get(
            "/api/v1/portfolio/history", params={"period": "all"}, headers=headers
        ).json()["points"]
        for point in (points[1], points[len(points) // 2], points[-1]):
            report = client.get(
                f"{REPORTS}/net-worth", params={"date": point["date"]}, headers=headers
            ).json()
            assert Decimal(report["total_net_worth"]) == Decimal(point["total_net_worth"])
            assert Decimal(report["total_holdings_value"]) == Decimal(
                point["total_holdings_value_base_currency"]
            )

    def test_unpriced_holding_is_left_out_not_zero(
        self, client: TestClient, headers: dict, portfolio: dict, quotes: dict
    ) -> None:
        quotes.clear()
        report = client.get(
            f"{REPORTS}/net-worth", params={"date": "2026-10-31"}, headers=headers
        ).json()

        assert report["has_unpriced"] is True
        assert report["holdings"][0]["value_base_currency"] is None
        assert Decimal(report["total_net_worth"]) == Decimal("100")

    def test_future_date_is_a_422(self, client: TestClient, headers: dict) -> None:
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        response = client.get(f"{REPORTS}/net-worth", params={"date": tomorrow}, headers=headers)
        assert response.status_code == 422

    def test_csv(self, client: TestClient, headers: dict, portfolio: dict) -> None:
        response = client.get(
            f"{REPORTS}/net-worth",
            params={"date": "2026-10-31", "format": "csv"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert 'filename="patrimonio_2026-10-31.csv"' in response.headers["content-disposition"]
        lines = response.content.decode("utf-8-sig").splitlines()
        assert any(
            line.startswith("Titoli;AAPL") and line.endswith(";Broker;10,00;100,00;EUR;1000,00")
            for line in lines
        )
        assert lines[-1] == "Totale;Patrimonio netto;al 2026-10-31, in EUR;;;;1100,00"


FLAT_RATE = "/api/v1/flat-rate"


@pytest.fixture
def flat_rate_year(client: TestClient, headers: dict, checking: dict) -> None:
    """Two 2025 invoices (one collected in January 2026) and an F24 paid in 2026."""
    params = {
        "profitability_coefficient": "0.78",
        "substitute_tax_rate": "0.05",
        "inps_rate": "0.2623",
        "rivalsa_rate": "0.04",
    }
    for year in (2025, 2026):
        assert client.patch(f"{FLAT_RATE}/years/{year}", json=params, headers=headers).is_success

    def invoice(number: str, issued: str, collected: str | None) -> None:
        response = client.post(
            f"{FLAT_RATE}/invoices",
            json={"client": "=Acme", "number": number, "issue_date": issued, "amount": "1000.00"},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        if collected:
            collect = client.post(
                f"{FLAT_RATE}/invoices/{response.json()['id']}/collect",
                json={"collected_on": collected, "account_id": checking["id"]},
                headers=headers,
            )
            assert collect.status_code == 200, collect.text

    invoice("1/2025", "2025-03-01", "2025-03-15")
    invoice("2/2025", "2025-12-10", "2026-01-12")
    response = client.post(
        f"{FLAT_RATE}/payments",
        json={
            "paid_on": "2026-06-30",
            "fiscal_year": 2025,
            "component": "inps",
            "kind": "balance",
            "amount": "100.00",
            "account_id": checking["id"],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text


class TestFlatRateReport:
    def test_matches_the_invoices_page(
        self, client: TestClient, headers: dict, flat_rate_year: None
    ) -> None:
        response = client.get(f"{REPORTS}/flat-rate", params={"year": 2025}, headers=headers)
        assert response.status_code == 200, response.text
        report = response.json()

        summary = client.get(
            f"{FLAT_RATE}/summary", params={"year": 2025}, headers=headers
        ).json()
        assert report["summary"] == summary
        # Issued or collected in the year, oldest first: both 2025 invoices.
        assert [i["number"] for i in report["invoices"]] == ["1/2025", "2/2025"]
        # The F24 for 2025, paid in 2026.
        assert [p["fiscal_year"] for p in report["payments"]] == [2025]

    def test_cash_basis_year(
        self, client: TestClient, headers: dict, flat_rate_year: None
    ) -> None:
        report = client.get(f"{REPORTS}/flat-rate", params={"year": 2026}, headers=headers).json()
        # Taxed in the year it was collected, though issued in 2025.
        assert [i["number"] for i in report["invoices"]] == ["2/2025"]
        assert report["invoices"][0]["fiscal_year"] == 2026

    def test_year_out_of_range_is_a_422(self, client: TestClient, headers: dict) -> None:
        response = client.get(f"{REPORTS}/flat-rate", params={"year": 1999}, headers=headers)
        assert response.status_code == 422

    def test_csv(self, client: TestClient, headers: dict, flat_rate_year: None) -> None:
        response = client.get(
            f"{REPORTS}/flat-rate", params={"year": 2025, "format": "csv"}, headers=headers
        )
        assert response.status_code == 200, response.text
        assert 'filename="piva_2025.csv"' in response.headers["content-disposition"]
        lines = response.content.decode("utf-8-sig").splitlines()
        assert lines[1].startswith("Anno;Ricavi incassati;;;;")
        invoice_lines = [line for line in lines if line.startswith("Fatture;")]
        assert invoice_lines[0].startswith("Fatture;1/2025;2025-03-01;2025-03-15;'=Acme;")
        assert invoice_lines[0].endswith(";incassata")
        assert any(
            line.startswith("F24;INPS — saldo 2025;2026-06-30;2025;;100,00") for line in lines
        )
