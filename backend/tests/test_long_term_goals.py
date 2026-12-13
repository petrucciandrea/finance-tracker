"""
Pillar 4's goals: a fixed monthly contribution (a PAC) beside the open-ended
"residual" goal, and giroconti made by hand counted toward a goal.

September 2026 is a closed month here, so the cascade reads on the quota
alone (10% of the income): no surplus, no tax rung.
"""

from decimal import Decimal

from fastapi.testclient import TestClient

GOALS_URL = "/api/v1/planning/goals"
WATERFALL_URL = "/api/v1/planning/waterfall"
EXECUTE_URL = "/api/v1/planning/waterfall/execute"
TRANSFERS_URL = "/api/v1/transactions/transfers"
DAY = "2026-09-20"


def _account(client: TestClient, headers: dict, name: str, balance: str | None = None) -> dict:
    payload: dict = {"name": name, "type": "checking", "currency": "EUR"}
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


def _pac(client: TestClient, headers: dict, name: str, amount: str, account_id: str) -> dict:
    return _goal(
        client,
        headers,
        account_id,
        name=name,
        kind="long_term",
        target_mode="open_ended",
        monthly_contribution=amount,
    )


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


def test_only_a_long_term_goal_takes_a_monthly_contribution(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    response = client.post(
        GOALS_URL,
        json={
            "name": "Auto",
            "kind": "medium_term",
            "target_mode": "fixed_amount",
            "target_amount": "5000.00",
            "monthly_contribution": "100.00",
        },
        headers=headers,
    )
    assert response.status_code == 422

    car = _goal(
        client, headers, name="Auto", kind="medium_term",
        target_mode="fixed_amount", target_amount="5000.00",
    )
    response = client.patch(
        f"{GOALS_URL}/{car['id']}", json={"monthly_contribution": "100.00"}, headers=headers
    )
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

    # Dropping the contribution would turn the PAC into a second residual.
    response = client.patch(
        f"{GOALS_URL}/{pac['id']}", json={"monthly_contribution": None}, headers=headers
    )
    assert response.status_code == 409


def test_a_new_goal_is_placed_above_the_residual_one(
    client: TestClient, registered_user: dict
) -> None:
    headers = registered_user["auth_headers"]
    broker = _account(client, headers, "Broker")
    rest = _goal(client, headers, name="Resto", kind="long_term", target_mode="open_ended")
    pac = _pac(client, headers, "PAC ETF", "200.00", broker["id"])

    goals = {g["name"]: g for g in client.get(GOALS_URL, headers=headers).json()}
    assert goals["PAC ETF"]["priority"] < goals["Resto"]["priority"]
    assert pac["monthly_contribution"] == "200.00"
    assert rest["monthly_contribution"] is None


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
    assert reasons["PAC ETF"].endswith("versamento mensile fisso")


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
    _goal(
        client, headers, broker["id"], name="Pensione", kind="long_term",
        target_mode="fixed_amount", target_amount="1000.00", monthly_contribution="100.00",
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
