"""
Pillar 4's goals: PACs (a monthly amount = the sum of their products, each
bought on a day of the month) beside the open-ended "residual" goal, and
giroconti made by hand counted toward a goal.

September 2026 is a closed month here, so the cascade reads on the quota
alone (10% of the income): no surplus, no tax rung.
"""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import SavingsGoal, SavingsGoalSource, User
from app.schemas import PacProductStatus
from app.services import pac as pac_service

GOALS_URL = "/api/v1/planning/goals"
WATERFALL_URL = "/api/v1/planning/waterfall"
EXECUTE_URL = "/api/v1/planning/waterfall/execute"
TRANSFERS_URL = "/api/v1/transactions/transfers"
DAY = "2026-09-20"


_SESSION: list[Session] = []


@pytest.fixture(autouse=True)
def _session(db_session: Session):
    # For `_since_september`: the helpers below take no session argument.
    _SESSION.append(db_session)
    yield
    _SESSION.clear()


def _since_september(goal_id: str) -> None:
    """
    A product added after its day counts from the month after. The cascade
    tests read September, so their PACs are made to exist since then rather
    than since whatever day the suite runs.
    """
    db = _SESSION[0]
    db.query(SavingsGoalSource).filter(SavingsGoalSource.goal_id == goal_id).update(
        {"created_at": datetime(2026, 9, 1)}
    )


@pytest.fixture(autouse=True)
def _offline_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    # Adding a product by symbol looks it up like a portfolio buy does.
    monkeypatch.setattr(
        "app.services.asset_prices._fetch_from_yahoo_finance", lambda symbol: Decimal("50.00")
    )
    monkeypatch.setattr(
        "app.services.asset_prices._fetch_currency_from_yahoo_finance", lambda symbol: "EUR"
    )
    for target in ("app.routers.portfolio.get_rate", "app.services.net_worth.get_rate"):
        monkeypatch.setattr(target, lambda db, f, t, d: Decimal("1"))


def _account(
    client: TestClient, headers: dict, name: str, balance: str | None = None, type_="checking"
) -> dict:
    payload: dict = {"name": name, "type": type_, "currency": "EUR"}
    if balance is not None:
        payload["starting_balance"] = balance
    response = client.post("/api/v1/accounts", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _income(client: TestClient, headers: dict, account_id: str, amount: str) -> None:
    response = client.post(
        "/api/v1/transactions",
        json={
            "account_id": account_id,
            "amount": amount,
            "currency": "EUR",
            "date": "2026-09-01",
            "type": "income",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text


def _goal(client: TestClient, headers: dict, account_id: str | None = None, **kwargs) -> dict:
    response = client.post(GOALS_URL, json=kwargs, headers=headers)
    assert response.status_code == 201, response.text
    goal = response.json()
    if account_id is not None:
        linked = client.post(
            f"{GOALS_URL}/{goal['id']}/sources", json={"account_id": account_id}, headers=headers
        )
        assert linked.status_code == 201, linked.text
    return goal


def _product(
    client: TestClient, headers: dict, goal_id: str, account_id: str, symbol: str,
    amount: str = "100.00", day: int = 5,
):
    return client.post(
        f"{GOALS_URL}/{goal_id}/sources",
        json={
            "account_id": account_id,
            "symbol": symbol,
            "asset_type": "etf",
            "monthly_amount": amount,
            "purchase_day": day,
        },
        headers=headers,
    )


def _pac(
    client: TestClient, headers: dict, name: str, amount: str, account_id: str, **goal
) -> dict:
    """A PAC whose giroconti land on `account_id`, with one product of `amount`."""
    created = _goal(
        client, headers, account_id, name=name, kind="long_term", pac=True,
        **({"target_mode": "open_ended"} | goal),
    )
    broker = _account(client, headers, f"Broker {name}", type_="investment")
    symbol = re.sub(r"[^A-Z0-9]", "", name.upper())
    added = _product(client, headers, created["id"], broker["id"], symbol, amount)
    assert added.status_code == 201, added.text
    _since_september(created["id"])
    return client.get(f"{GOALS_URL}/{created['id']}", headers=headers).json()


def _waterfall(client: TestClient, headers: dict) -> dict:
    response = client.get(f"{WATERFALL_URL}?date={DAY}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _step(body: dict, name: str) -> dict:
    return next(s for s in body["steps"] if s["name"] == name)


def _transfer(client: TestClient, headers: dict, from_id: str, to_id: str, amount: str, **extra):
    return client.post(
        TRANSFERS_URL,
        json={
            "from_account_id": from_id,
            "to_account_id": to_id,
            "amount": amount,
            "date": "2026-09-05",
            **extra,
        },
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_only_a_long_term_goal_can_be_a_pac(client: TestClient, registered_user: dict) -> None:
    headers = registered_user["auth_headers"]
    response = client.post(
        GOALS_URL,
        json={
            "name": "Auto",
            "kind": "medium_term",
            "target_mode": "fixed_amount",
            "target_amount": "5000.00",
            "pac": True,
        },
        headers=headers,
    )
    assert response.status_code == 422

    car = _goal(
        client, headers, name="Auto", kind="medium_term",
        target_mode="fixed_amount", target_amount="5000.00",
    )
    response = client.patch(f"{GOALS_URL}/{car['id']}", json={"pac": True}, headers=headers)
    assert response.status_code == 422


def test_open_ended_goals_with_a_contribution_coexist_with_one_residual(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    broker = _account(client, headers, "Broker")
    pac = _pac(client, headers, "PAC ETF", "200.00", broker["id"])
    _pac(client, headers, "BTC", "50.00", broker["id"])
    _goal(client, headers, name="Resto", kind="long_term", target_mode="open_ended")

    # A second goal that takes "the rest" could never receive anything.
    response = client.post(
        GOALS_URL,
        json={"name": "Altro", "kind": "long_term", "target_mode": "open_ended"},
        headers=headers,
    )
    assert response.status_code == 409

    # No longer a PAC, it would become a second residual.
    response = client.patch(f"{GOALS_URL}/{pac['id']}", json={"pac": False}, headers=headers)
    assert response.status_code == 409


def test_a_new_goal_is_placed_above_the_residual_one(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    broker = _account(client, headers, "Broker")
    _goal(client, headers, name="Resto", kind="long_term", target_mode="open_ended")
    _pac(client, headers, "PAC ETF", "200.00", broker["id"])

    goals = {g["name"]: g for g in client.get(GOALS_URL, headers=headers).json()}
    assert goals["PAC ETF"]["priority"] < goals["Resto"]["priority"]
    assert goals["PAC ETF"]["pac"] is True
    assert Decimal(goals["PAC ETF"]["monthly_contribution"]) == Decimal("200.00")
    assert goals["Resto"]["monthly_contribution"] is None


# ---------------------------------------------------------------------------
# The cascade
# ---------------------------------------------------------------------------


def test_a_contribution_takes_its_amount_and_lets_the_cascade_go_on(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker")
    wallet = _account(client, headers, "Wallet")
    _income(client, headers, main["id"], "3000.00")  # quota 300
    _pac(client, headers, "PAC ETF", "100.00", broker["id"])
    _pac(client, headers, "BTC", "50.00", wallet["id"])
    _goal(client, headers, broker["id"], name="Resto", kind="long_term", target_mode="open_ended")

    body = _waterfall(client, headers)

    pac = _step(body, "PAC ETF")
    assert Decimal(pac["allocated_amount"]) == Decimal("100.00")
    assert Decimal(pac["monthly_contribution"]) == Decimal("100.00")
    assert Decimal(pac["this_month_amount"]) == Decimal("100.00")
    assert Decimal(_step(body, "BTC")["allocated_amount"]) == Decimal("50.00")
    assert Decimal(_step(body, "Resto")["allocated_amount"]) == Decimal("150.00")
    reasons = {a["goal_name"]: a["reason"] for a in body["actions"]}
    assert reasons["PAC ETF"].endswith("versamento mensile del PAC")


def test_a_contribution_comes_after_pillars_two_and_three(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    deposit = _account(client, headers, "Deposito", balance="750.00")
    broker = _account(client, headers, "Broker")
    _income(client, headers, main["id"], "3000.00")  # quota 300
    _goal(
        client, headers, deposit["id"], name="Emergenza", kind="emergency_fund",
        target_mode="fixed_amount", target_amount="1000.00",
    )
    _pac(client, headers, "PAC ETF", "100.00", broker["id"])

    body = _waterfall(client, headers)

    assert Decimal(_step(body, "Emergenza")["allocated_amount"]) == Decimal("250.00")
    pac = _step(body, "PAC ETF")
    # Covered only in part: the row says so, the order of the pillars holds.
    assert Decimal(pac["allocated_amount"]) == Decimal("50.00")
    assert Decimal(pac["this_month_amount"]) == Decimal("50.00")
    assert Decimal(pac["monthly_contribution"]) == Decimal("100.00")


def test_what_was_paid_in_this_month_lowers_what_the_contribution_asks(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker")
    _income(client, headers, main["id"], "3000.00")
    pac = _pac(client, headers, "PAC ETF", "100.00", broker["id"])

    executed = client.post(
        EXECUTE_URL,
        json={
            "date": DAY,
            "items": [{"goal_id": pac["id"], "from_account_id": main["id"], "amount": "60.00"}],
        },
        headers=headers,
    )
    assert executed.status_code == 200, executed.text

    step = _step(_waterfall(client, headers), "PAC ETF")
    assert Decimal(step["allocated_amount"]) == Decimal("40.00")
    assert Decimal(step["this_month_amount"]) == Decimal("100.00")


def test_a_contribution_stops_at_a_fixed_target(client: TestClient, registered_user: dict) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker", balance="930.00")
    _income(client, headers, main["id"], "3000.00")
    _pac(
        client, headers, "Pensione", "100.00", broker["id"],
        target_mode="fixed_amount", target_amount="1000.00",
    )

    # 930 of 1000 is below the 95% band: the gap of 70 caps the contribution.
    assert Decimal(_step(_waterfall(client, headers), "Pensione")["allocated_amount"]) == Decimal(
        "70.00"
    )


# ---------------------------------------------------------------------------
# Giroconti made by hand
# ---------------------------------------------------------------------------


def test_a_giroconto_from_the_form_counts_toward_the_goal(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker")
    _income(client, headers, main["id"], "3000.00")
    pac = _pac(client, headers, "PAC ETF", "100.00", broker["id"])

    response = _transfer(client, headers, main["id"], broker["id"], "100.00", goal_id=pac["id"])
    assert response.status_code == 201, response.text
    assert response.json()[0]["description"] == "Risparmio: PAC ETF"

    body = _waterfall(client, headers)
    assert Decimal(body["already_allocated"]) == Decimal("100.00")
    step = _step(body, "PAC ETF")
    assert Decimal(step["allocated_amount"]) == Decimal("0.00")
    assert Decimal(step["this_month_amount"]) == Decimal("100.00")


def test_a_giroconto_into_another_account_is_refused_whole(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker")
    other = _account(client, headers, "Altro")
    _income(client, headers, main["id"], "3000.00")
    pac = _pac(client, headers, "PAC ETF", "100.00", broker["id"])

    response = _transfer(client, headers, main["id"], other["id"], "100.00", goal_id=pac["id"])
    assert response.status_code == 422

    listed = client.get(
        "/api/v1/transactions", params={"account_id": other["id"]}, headers=headers
    ).json()
    assert listed["data"] == []


def test_an_earlier_giroconto_can_be_linked_and_unlinked(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker")
    _income(client, headers, main["id"], "3000.00")
    pac = _pac(client, headers, "PAC ETF", "100.00", broker["id"])
    outgoing, incoming = _transfer(client, headers, main["id"], broker["id"], "100.00").json()
    month_url = f"{GOALS_URL}/{pac['id']}/transfers?date={DAY}"

    month = client.get(month_url, headers=headers).json()
    assert [c["transaction_id"] for c in month["candidates"]] == [incoming["id"]]
    assert month["candidates"][0]["from_account_name"] == "Conto"
    assert month["counted"] == []

    # The list shows a giroconto by its outgoing leg: that id works too.
    linked = client.post(
        f"{GOALS_URL}/{pac['id']}/allocations",
        json={"transaction_id": outgoing["id"]},
        headers=headers,
    )
    assert linked.status_code == 201, linked.text
    assert linked.json()["transaction_id"] == incoming["id"]
    assert Decimal(_waterfall(client, headers)["already_allocated"]) == Decimal("100.00")

    again = client.post(
        f"{GOALS_URL}/{pac['id']}/allocations",
        json={"transaction_id": incoming["id"]},
        headers=headers,
    )
    assert again.status_code == 409

    month = client.get(month_url, headers=headers).json()
    assert month["candidates"] == []
    assert month["counted"][0]["allocation_id"] == linked.json()["id"]

    unlinked = client.delete(
        f"{GOALS_URL}/{pac['id']}/allocations/{linked.json()['id']}", headers=headers
    )
    assert unlinked.status_code == 204
    assert Decimal(_waterfall(client, headers)["already_allocated"]) == Decimal("0.00")
    month = client.get(month_url, headers=headers).json()
    assert [c["transaction_id"] for c in month["candidates"]] == [incoming["id"]]


def test_only_a_giroconto_can_be_linked(client: TestClient, registered_user: dict) -> None:
    headers = registered_user["auth_headers"]
    broker = _account(client, headers, "Broker")
    pac = _pac(client, headers, "PAC ETF", "100.00", broker["id"])
    income = client.post(
        "/api/v1/transactions",
        json={
            "account_id": broker["id"],
            "amount": "100.00",
            "currency": "EUR",
            "date": "2026-09-05",
            "type": "income",
        },
        headers=headers,
    ).json()

    response = client.post(
        f"{GOALS_URL}/{pac['id']}/allocations",
        json={"transaction_id": income["id"]},
        headers=headers,
    )
    assert response.status_code == 422


def test_deleting_a_linked_giroconto_frees_the_quota(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto")
    broker = _account(client, headers, "Broker")
    _income(client, headers, main["id"], "3000.00")
    pac = _pac(client, headers, "PAC ETF", "100.00", broker["id"])
    outgoing, _ = _transfer(
        client, headers, main["id"], broker["id"], "100.00", goal_id=pac["id"]
    ).json()

    deleted = client.delete(f"/api/v1/transactions/{outgoing['id']}", headers=headers)
    assert deleted.status_code == 204

    step = _step(_waterfall(client, headers), "PAC ETF")
    assert Decimal(step["allocated_amount"]) == Decimal("100.00")


# ---------------------------------------------------------------------------
# A PAC's products
# ---------------------------------------------------------------------------


def _empty_pac(client: TestClient, headers: dict) -> tuple[dict, dict]:
    goal = _goal(
        client, headers, name="PAC", kind="long_term", target_mode="open_ended", pac=True
    )
    broker = _account(client, headers, "Broker", type_="investment")
    return goal, broker


def test_the_monthly_amount_is_the_sum_of_the_products(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    url = f"{GOALS_URL}/{goal['id']}"
    # Neither held yet: a PAC starts before its first purchase.
    vwce = _product(client, headers, goal["id"], broker["id"], "VWCE.DE", "100.00", 5)
    assert vwce.status_code == 201, vwce.text
    cspx = _product(client, headers, goal["id"], broker["id"], "CSPX.L", "150.00", 16)
    assert cspx.status_code == 201, cspx.text
    _since_september(goal["id"])
    assert Decimal(client.get(url, headers=headers).json()["monthly_contribution"]) == Decimal(
        "250.00"
    )

    edited = client.patch(
        f"{url}/sources/{cspx.json()['id']}",
        json={"monthly_amount": "100.00", "purchase_day": 20},
        headers=headers,
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["purchase_day"] == 20
    assert client.delete(f"{url}/sources/{vwce.json()['id']}", headers=headers).status_code == 204
    assert Decimal(client.get(url, headers=headers).json()["monthly_contribution"]) == Decimal(
        "100.00"
    )

    # A PAC without products asks nothing and still doesn't take the rest.
    body = client.get(f"{WATERFALL_URL}?date={DAY}", headers=headers).json()
    assert _step(body, "PAC")["pac"] is True


def test_a_product_needs_a_pac_a_holding_and_a_broker(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    plain = _goal(client, headers, name="Resto", kind="long_term", target_mode="open_ended")
    checking = _account(client, headers, "Conto")

    # Not a PAC: no amount and day.
    assert _product(client, headers, plain["id"], broker["id"], "VWCE.DE").status_code == 422
    # Not a broker.
    assert _product(client, headers, goal["id"], checking["id"], "VWCE.DE").status_code == 422
    # Cash isn't bought.
    cash = client.post(
        f"{GOALS_URL}/{goal['id']}/sources",
        json={"account_id": broker["id"], "monthly_amount": "100.00", "purchase_day": 5},
        headers=headers,
    )
    assert cash.status_code == 422
    # Both or neither.
    half = client.post(
        f"{GOALS_URL}/{goal['id']}/sources",
        json={"account_id": broker["id"], "symbol": "VWCE.DE", "asset_type": "etf",
              "monthly_amount": "100.00"},
        headers=headers,
    )
    assert half.status_code == 422
    # Without a plan, a product not held is still refused: it would count nothing.
    unheld = client.post(
        f"{GOALS_URL}/{goal['id']}/sources",
        json={"account_id": broker["id"], "symbol": "VWCE.DE", "asset_type": "etf"},
        headers=headers,
    )
    assert unheld.status_code == 422


def test_a_product_belongs_to_one_goal(client: TestClient, registered_user: dict) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    other = _goal(
        client, headers, name="PAC 2", kind="long_term", target_mode="open_ended", pac=True
    )
    assert _product(client, headers, goal["id"], broker["id"], "VWCE.DE").status_code == 201
    assert _product(client, headers, goal["id"], broker["id"], "VWCE.DE").status_code == 409
    assert _product(client, headers, other["id"], broker["id"], "VWCE.DE").status_code == 409


def test_no_longer_a_pac_keeps_the_products_as_plain_sources(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    _goal(client, headers, name="Resto", kind="long_term", target_mode="fixed_amount",
          target_amount="1000.00")
    assert _product(client, headers, goal["id"], broker["id"], "VWCE.DE").status_code == 201

    body = client.patch(
        f"{GOALS_URL}/{goal['id']}", json={"pac": False}, headers=headers
    ).json()
    assert body["monthly_contribution"] is None
    assert [s["monthly_amount"] for s in body["sources"]] == [None]


def test_a_long_term_target_can_be_dropped_for_a_pac_already_above_it(
    client: TestClient, registered_user: dict
) -> None:
    """A PAC created with its monthly amount typed as the target reads as reached."""
    headers = registered_user["auth_headers"]
    main = _account(client, headers, "Conto", "0")
    broker = _account(client, headers, "Cassa broker", "1000.00")
    _income(client, headers, main["id"], "3000.00")
    goal = _pac(
        client, headers, "PAC", "300.00", broker["id"],
        target_mode="fixed_amount", target_amount="300.00",
    )
    assert _step(_waterfall(client, headers), "PAC")["is_funded"] is True

    response = client.patch(
        f"{GOALS_URL}/{goal['id']}",
        json={"target_mode": "open_ended", "target_amount": None},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    step = _step(_waterfall(client, headers), "PAC")
    assert step["is_funded"] is False
    assert Decimal(step["allocated_amount"]) == Decimal("300.00")


# ---------------------------------------------------------------------------
# Was each product bought this month?
# ---------------------------------------------------------------------------


def _buy(client: TestClient, headers: dict, account_id: str, symbol: str, on: date, price: str):
    response = client.post(
        "/api/v1/portfolio/transactions",
        json={"account_id": account_id, "symbol": symbol, "asset_type": "etf", "type": "buy",
              "quantity": "1", "price": price, "date": on.isoformat()},
        headers=headers,
    )
    assert response.status_code == 201, response.text


def _statuses(db: Session, email: str, on: date, today: date) -> dict[str, PacProductStatus]:
    user = db.query(User).filter(User.email == email).one()
    goals = db.query(SavingsGoal).filter(SavingsGoal.user_id == user.id).all()
    rows = pac_service.month_status(db, user, goals, on, today)
    return {p.symbol: p.status for items in rows.values() for p in items}


def test_each_products_purchase_is_read_from_the_portfolio(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    # Monday 5 October 2026: all four due that day.
    for symbol in ("AAA", "BBB", "CCC", "DDD"):
        added = _product(client, headers, goal["id"], broker["id"], symbol, "100.00", 5)
    assert added.status_code == 201
    # Added long before October, so none "starts next month".
    db_session.query(SavingsGoalSource).update({"created_at": datetime(2026, 9, 1)})
    _buy(client, headers, broker["id"], "AAA", date(2026, 10, 5), "95.00")  # whole shares: ~100
    _buy(client, headers, broker["id"], "BBB", date(2026, 10, 5), "40.00")
    _buy(client, headers, broker["id"], "AAA", date(2026, 9, 5), "100.00")  # last month's

    october = date(2026, 10, 1)
    on_the_day = _statuses(db_session, registered_user["email"], october, date(2026, 10, 6))
    assert on_the_day == {
        "AAA": PacProductStatus.done,
        "BBB": PacProductStatus.partial,
        "CCC": PacProductStatus.scheduled,  # still within the grace days
        "DDD": PacProductStatus.scheduled,
    }
    later = _statuses(db_session, registered_user["email"], october, date(2026, 10, 9))
    assert later["CCC"] == PacProductStatus.late


def test_a_product_added_after_its_day_starts_next_month(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    added = _product(client, headers, goal["id"], broker["id"], "AAA", "100.00", 1)
    assert added.status_code == 201
    added = _product(client, headers, goal["id"], broker["id"], "BBB", "100.00", 1)
    assert added.status_code == 201
    db_session.query(SavingsGoalSource).update({"created_at": datetime(2026, 10, 20)})
    # Bought anyway before the PAC was entered: that counts.
    _buy(client, headers, broker["id"], "BBB", date(2026, 10, 2), "100.00")

    statuses = _statuses(
        db_session, registered_user["email"], date(2026, 10, 1), date(2026, 10, 25)
    )
    assert statuses == {"AAA": PacProductStatus.next_month, "BBB": PacProductStatus.done}
    # Starting next month means not in this month's amount either.
    model = db_session.get(SavingsGoal, goal["id"])
    assert model.contribution_in(2026, 10) == Decimal("0")
    assert model.contribution_in(2026, 11) == Decimal("200.00")


def test_a_pause_started_after_the_day_covers_that_month(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    """Stopped on the 14th with the 7th's purchase not made: no "late" for it."""
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    btc = _product(client, headers, goal["id"], broker["id"], "AAA", "25.00", 7).json()
    _product(client, headers, goal["id"], broker["id"], "BBB", "160.00", 7)
    db_session.query(SavingsGoalSource).update({"created_at": datetime(2026, 9, 1)})
    client.patch(
        f"{GOALS_URL}/{goal['id']}/sources/{btc['id']}",
        json={"paused_since": "2026-10-14"},
        headers=headers,
    )

    statuses = _statuses(
        db_session, registered_user["email"], date(2026, 10, 1), date(2026, 10, 14)
    )
    assert statuses == {"AAA": PacProductStatus.paused, "BBB": PacProductStatus.late}
    model = db_session.get(SavingsGoal, goal["id"])
    assert model.contribution_in(2026, 9) == Decimal("185.00")  # before the pause
    assert model.contribution_in(2026, 10) == Decimal("160.00")


def test_the_purchase_day_is_a_working_day_inside_the_month() -> None:
    assert pac_service.due_date(2027, 2, 31) == date(2027, 3, 1)  # Sun 28 Feb → Mon 1 Mar
    assert pac_service.due_date(2026, 4, 31) == date(2026, 4, 30)
    assert pac_service.due_date(2026, 8, 15) == date(2026, 8, 17)  # Ferragosto (Sat) → Mon
    assert pac_service.due_date(2026, 10, 5) == date(2026, 10, 5)


def test_a_late_purchase_raises_an_alert_and_an_upcoming_one_is_a_commitment(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    headers = registered_user["auth_headers"]
    today = date.today()
    goal, broker = _empty_pac(client, headers)
    late_day = today - timedelta(days=10)
    soon_day = today + timedelta(days=3)
    if late_day.month != today.month or soon_day.month != today.month:
        pytest.skip("needs a date with ten days before and three after in the same month")
    added = _product(client, headers, goal["id"], broker["id"], "AAA", "100.00", late_day.day)
    assert added.status_code == 201
    added = _product(client, headers, goal["id"], broker["id"], "BBB", "80.00", soon_day.day)
    assert added.status_code == 201
    first = datetime(today.year, today.month, 1)
    db_session.query(SavingsGoalSource).update({"created_at": first})

    body = client.get("/api/v1/alerts", headers=headers).json()
    kinds = {a["kind"] for a in body["alerts"]}
    assert "pac_purchase_late" in kinds
    broker_commitment = next(c for c in body["commitments"] if c["account_id"] == broker["id"])
    labels = [i["label"] for i in broker_commitment["items"]]
    # Only the one due within the week, and only until it's bought.
    assert labels == ["PAC · BBB"]
    assert "account_short" in kinds  # the broker holds nothing


# ---------------------------------------------------------------------------
# A product on pause
# ---------------------------------------------------------------------------


def test_a_paused_product_asks_nothing_in_its_months_only(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    vwce = _product(client, headers, goal["id"], broker["id"], "AAA", "100.00", 5).json()
    _product(client, headers, goal["id"], broker["id"], "BBB", "50.00", 5)
    db_session.query(SavingsGoalSource).update({"created_at": datetime(2026, 9, 1)})
    url = f"{GOALS_URL}/{goal['id']}/sources/{vwce['id']}"

    # A rebalance: no AAA in October (day 5), back in November.
    paused = client.patch(
        url, json={"paused_since": "2026-10-01", "resume_on": "2026-11-01"}, headers=headers
    )
    assert paused.status_code == 200, paused.text

    model = db_session.get(SavingsGoal, goal["id"])
    assert model.contribution_in(2026, 9) == Decimal("150.00")
    assert model.contribution_in(2026, 10) == Decimal("50.00")
    assert model.contribution_in(2026, 11) == Decimal("150.00")

    october = _statuses(
        db_session, registered_user["email"], date(2026, 10, 1), date(2026, 10, 20)
    )
    assert october == {"AAA": PacProductStatus.paused, "BBB": PacProductStatus.late}
    # Bought anyway: that is what happened.
    _buy(client, headers, broker["id"], "AAA", date(2026, 10, 5), "100.00")
    october = _statuses(
        db_session, registered_user["email"], date(2026, 10, 1), date(2026, 10, 20)
    )
    assert october["AAA"] == PacProductStatus.done


def test_a_pause_starts_open_ended_and_ends_when_resumed(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    product = _product(client, headers, goal["id"], broker["id"], "AAA", "100.00", 5).json()
    url = f"{GOALS_URL}/{goal['id']}/sources/{product['id']}"
    today = date.today()

    # Resuming what isn't paused makes no sense.
    nothing = client.patch(url, json={"resume_on": today.isoformat()}, headers=headers)
    assert nothing.status_code == 422

    paused = client.patch(url, json={"paused_since": today.isoformat()}, headers=headers).json()
    assert paused["paused_since"] == today.isoformat()
    assert paused["resume_on"] is None
    # This month too: "stop" doesn't wait for next month.
    goal_now = client.get(f"{GOALS_URL}/{goal['id']}", headers=headers).json()
    assert Decimal(goal_now["monthly_contribution"]) == Decimal("0")

    # An end before the start, sent together, is refused.
    bad = client.patch(
        url,
        json={
            "paused_since": today.isoformat(),
            "resume_on": (today - timedelta(days=1)).isoformat(),
        },
        headers=headers,
    )
    assert bad.status_code == 422

    # Resumed the same day: as if it never was.
    resumed = client.patch(url, json={"resume_on": today.isoformat()}, headers=headers).json()
    assert resumed["paused_since"] is None and resumed["resume_on"] is None

    # Resumed later: the pause stays on record for the months it covered.
    client.patch(url, json={"paused_since": "2026-10-01"}, headers=headers)
    later = client.patch(url, json={"resume_on": "2026-11-10"}, headers=headers).json()
    assert (later["paused_since"], later["resume_on"]) == ("2026-10-01", "2026-11-10")
    # The plan itself is untouched by a pause.
    assert Decimal(later["monthly_amount"]) == Decimal("100.00") and later["purchase_day"] == 5


def test_a_weekend_day_counts_from_the_working_day_the_broker_buys(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    """Day 12 of December 2026 is a Saturday: the purchase is Monday the 14th."""
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    _product(client, headers, goal["id"], broker["id"], "AAA", "160.00", 12)
    db_session.query(SavingsGoalSource).update({"created_at": datetime(2026, 12, 14, 11, 0)})

    statuses = _statuses(
        db_session, registered_user["email"], date(2026, 12, 1), date(2026, 12, 14)
    )
    assert statuses == {"AAA": PacProductStatus.scheduled}
    model = db_session.get(SavingsGoal, goal["id"])
    assert model.contribution_in(2026, 12) == Decimal("160.00")


def test_a_product_row_carries_what_the_purchase_form_needs(
    client: TestClient, registered_user: dict, db_session: Session
) -> None:
    headers = registered_user["auth_headers"]
    goal, broker = _empty_pac(client, headers)
    _product(client, headers, goal["id"], broker["id"], "AAA", "100.00", 31)

    step = _step(client.get(WATERFALL_URL, headers=headers).json(), "PAC")
    (row,) = step["pac_products"]
    assert (row["asset_type"], row["asset_currency"]) == ("etf", "EUR")
    # The quote cached when the product was looked up, never a fetch here.
    assert Decimal(row["last_price"]) == Decimal("50.00")
    assert row["last_price_date"] == date.today().isoformat()

    # Recording the purchase is the portfolio's own buy: the row reads it.
    _buy(client, headers, broker["id"], "AAA", date.today(), "100.00")
    step = _step(client.get(WATERFALL_URL, headers=headers).json(), "PAC")
    assert step["pac_products"][0]["status"] == "done"
