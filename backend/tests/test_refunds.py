"""
Tests for returns (resi) on the user's own expenses: an `expense` with a
positive amount pointing at the expense it gives part of back.

The story: 80 EUR of clothes in October, 30 EUR back from a return in November.
The spend reads 80 in October and -30 in November, never +30 of income.
"""

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import User
from app.services.necessity import income_total, spend_by_necessity

TRANSACTIONS = "/api/v1/transactions"
NET_WORTH = "/api/v1/portfolio/net-worth"


@pytest.fixture
def headers(registered_user: dict) -> dict:
    return registered_user["auth_headers"]


@pytest.fixture
def card(client: TestClient, headers: dict) -> dict:
    response = client.post(
        "/api/v1/accounts",
        json={"name": "Carta", "type": "checking", "currency": "EUR", "starting_balance": "1000"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def clothes(client: TestClient, headers: dict) -> dict:
    response = client.post(
        "/api/v1/categories",
        json={"name": "Abbigliamento", "type": "expense", "necessity_level": "useful"},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _post(client: TestClient, headers: dict, **fields):
    return client.post(TRANSACTIONS, json=fields, headers=headers)


def _purchase(
    client: TestClient, headers: dict, card: dict, clothes: dict, **overrides
) -> dict:
    fields = {
        "account_id": card["id"],
        "category_id": clothes["id"],
        "amount": "-80.00",
        "currency": "EUR",
        "date": "2026-10-10",
        "type": "expense",
        "description": "Giacca",
        **overrides,
    }
    response = _post(client, headers, **fields)
    assert response.status_code == 201, response.text
    return response.json()


def _return(client: TestClient, headers: dict, card: dict, expense: dict, **overrides):
    fields = {
        "account_id": card["id"],
        "amount": "30.00",
        "currency": "EUR",
        "date": "2026-11-05",
        "type": "expense",
        "refunds_transaction_id": expense["id"],
        **overrides,
    }
    return _post(client, headers, **fields)


def _summary(client: TestClient, headers: dict, **params) -> list[dict]:
    response = client.get(f"{TRANSACTIONS}/summary", params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _category_name(client: TestClient, headers: dict, category_id: str) -> str:
    categories = client.get("/api/v1/categories", headers=headers).json()
    return next(c["name"] for c in categories if c["id"] == category_id)


def test_return_lowers_the_spend_of_its_own_month_and_is_not_income(
    client: TestClient,
    headers: dict,
    registered_user: dict,
    db_session: Session,
    card: dict,
    clothes: dict,
) -> None:
    expense = _purchase(client, headers, card, clothes)

    response = _return(client, headers, card, expense)

    assert response.status_code == 201, response.text
    refund = response.json()
    assert refund["type"] == "expense"
    assert Decimal(refund["amount"]) == Decimal("30")
    # Same category as the purchase, a description saying what it is.
    assert refund["category_id"] == clothes["id"]
    assert refund["description"] == "Reso: Giacca"

    october = _summary(client, headers, date_from="2026-10-01", date_to="2026-10-31")
    november = _summary(
        client, headers, group_by=["category"], date_from="2026-11-01", date_to="2026-11-30"
    )
    assert Decimal(october[0]["total_amount_base_currency"]) == Decimal("-80.00")
    assert [(i["category_name"], Decimal(i["total_amount_base_currency"])) for i in november] == [
        ("Abbigliamento", Decimal("30.00"))
    ]

    user = db_session.query(User).filter_by(email=registered_user["email"]).one()
    november_range = {"date_from": date(2026, 11, 1), "date_to": date(2026, 11, 30)}
    assert income_total(db_session, user, **november_range) == Decimal("0")
    # Spend is reported positive: the return is 30 less of it.
    assert spend_by_necessity(db_session, user, **november_range)["useful"] == Decimal("-30")

    balance = next(
        a for a in client.get(NET_WORTH, headers=headers).json()["accounts"]
        if a["account_name"] == "Carta"
    )
    assert Decimal(balance["balance"]) == Decimal("950")

    fetched = client.get(f"{TRANSACTIONS}/{expense['id']}", headers=headers).json()
    assert Decimal(fetched["refunded_amount"]) == Decimal("30")


def test_return_lowers_the_budget_of_the_month_it_arrives_in(
    client: TestClient, headers: dict, card: dict, clothes: dict
) -> None:
    budget = client.post(
        "/api/v1/budgets",
        json={
            "category_id": clothes["id"],
            "period": "monthly",
            "amount_limit": "100",
            "start_date": "2026-10-01",
        },
        headers=headers,
    )
    assert budget.status_code == 201, budget.text
    expense = _purchase(client, headers, card, clothes)
    _purchase(client, headers, card, clothes, date="2026-11-01", amount="-50.00")
    assert _return(client, headers, card, expense).status_code == 201

    status = client.get(
        "/api/v1/budgets/status", params={"date": "2026-11-15"}, headers=headers
    ).json()
    item = status[0] if isinstance(status, list) else status["data"][0]
    assert Decimal(item["amount_spent"]) == Decimal("20")


def test_return_is_capped_at_the_own_share(
    client: TestClient, headers: dict, card: dict, clothes: dict
) -> None:
    expense = _purchase(client, headers, card, clothes, lent_amount="40.00")

    assert _return(client, headers, card, expense, amount="40.01").status_code == 422
    assert _return(client, headers, card, expense, amount="25.00").status_code == 201
    assert _return(client, headers, card, expense, amount="15.01").status_code == 422
    assert _return(client, headers, card, expense, amount="15.00").status_code == 201


def test_return_rules(client: TestClient, headers: dict, card: dict, clothes: dict) -> None:
    expense = _purchase(client, headers, card, clothes)
    usd = client.post(
        "/api/v1/accounts",
        json={"name": "USD", "type": "checking", "currency": "USD"},
        headers=headers,
    ).json()

    assert _return(client, headers, card, expense, date="2026-10-09").status_code == 422
    assert (
        _return(client, headers, usd, expense, currency="USD").status_code == 422
    )
    assert _return(client, headers, card, expense, amount="-30.00").status_code == 422
    assert _return(client, headers, card, expense, type="income").status_code == 422
    assert _return(client, headers, card, expense, lent_amount="10").status_code == 422
    refund = _return(client, headers, card, expense).json()
    # A return of a return isn't a thing.
    assert _return(client, headers, card, refund, amount="1.00").status_code == 422


def test_expense_with_returns_cannot_be_deleted_shrunk_or_moved_after_them(
    client: TestClient, headers: dict, card: dict, clothes: dict
) -> None:
    expense = _purchase(client, headers, card, clothes)
    refund = _return(client, headers, card, expense).json()

    url = f"{TRANSACTIONS}/{expense['id']}"
    assert client.delete(url, headers=headers).status_code == 409
    assert client.patch(url, json={"amount": "-29.00"}, headers=headers).status_code == 409
    assert client.patch(url, json={"date": "2026-11-06"}, headers=headers).status_code == 409
    assert client.patch(url, json={"amount": "-60.00"}, headers=headers).status_code == 200

    assert client.delete(f"{TRANSACTIONS}/{refund['id']}", headers=headers).status_code == 204
    assert client.delete(url, headers=headers).status_code == 204


def test_imported_income_becomes_a_return_and_back(
    client: TestClient,
    headers: dict,
    registered_user: dict,
    db_session: Session,
    card: dict,
    clothes: dict,
) -> None:
    expense = _purchase(client, headers, card, clothes)
    # A CSV import types every positive row as income.
    imported = _post(
        client, headers, account_id=card["id"], amount="30.00", currency="EUR",
        date="2026-11-05", type="income", description="STORNO NEGOZIO",
    ).json()
    user = db_session.query(User).filter_by(email=registered_user["email"]).one()
    november = {"date_from": date(2026, 11, 1), "date_to": date(2026, 11, 30)}
    assert income_total(db_session, user, **november) == Decimal("30")

    linked = client.patch(
        f"{TRANSACTIONS}/{imported['id']}",
        json={"refunds_transaction_id": expense["id"]},
        headers=headers,
    )

    assert linked.status_code == 200, linked.text
    body = linked.json()
    assert body["type"] == "expense"
    assert Decimal(body["amount"]) == Decimal("30")
    assert body["category_id"] == clothes["id"]
    assert body["description"] == "STORNO NEGOZIO"
    assert income_total(db_session, user, **november) == Decimal("0")

    unlinked = client.patch(
        f"{TRANSACTIONS}/{imported['id']}",
        json={"refunds_transaction_id": None},
        headers=headers,
    )
    assert unlinked.status_code == 200, unlinked.text
    assert unlinked.json()["type"] == "income"
    assert _category_name(client, headers, unlinked.json()["category_id"]) == "Varie"
    assert income_total(db_session, user, **november) == Decimal("30")


def test_a_repayment_cannot_become_a_return(
    client: TestClient, headers: dict, card: dict, clothes: dict
) -> None:
    dinner = _purchase(client, headers, card, clothes, lent_amount="40.00")
    repayment = _post(
        client, headers, account_id=card["id"], amount="40.00", currency="EUR",
        date="2026-11-05", type="income", repays_transaction_id=dinner["id"],
    ).json()
    other = _purchase(client, headers, card, clothes, date="2026-10-11")

    response = client.patch(
        f"{TRANSACTIONS}/{repayment['id']}",
        json={"refunds_transaction_id": other["id"]},
        headers=headers,
    )

    assert response.status_code == 409
