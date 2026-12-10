"""Rules that break a tier limit or cannot be paid are skipped, recorded and reported."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from tests.integration.test_balance_split import (
    PREVIEW,
    RUN,
    _count,
    _preview,
    _rule,
    _salary_balance,
    _verified_limits,
)
from tests.integration.test_salary_collection import _StubEmailProvider
from tests.integration.test_split_execution import (  # noqa: F401
    _prepare,
    _salary,
    split_api,
)

from paysplit.modules.ledger.models import LedgerTransaction
from paysplit.modules.notifications.models import Notification
from paysplit.modules.splits.models import SplitExecution
from paysplit.worker import Job, run_once


def _wallet(client, headers, name: str = "Rent") -> str:
    response = client.post(
        "/api/v1/wallets", headers=headers, json={"name": name, "category": "rent"}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _split_notifications(pg_session_factory) -> list[Notification]:
    with pg_session_factory() as session:
        return list(session.scalars(select(Notification).where(Notification.type.like("split_%"))))


def _outcome(body: dict) -> list[tuple[int, str | None]]:
    return [(item["allocated_kobo"], item["reason"]) for item in body["items"]]


def test_a_rule_over_a_limit_is_skipped_and_the_others_still_run_automatically(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "limit-auto")
    # The fixture rule takes 25,000 first; 30,000 breaks the cap and 10,000 does not.
    rent, school = _wallet(client, headers), _wallet(client, headers, "School")
    _rule(client, headers, priority=2, method="fixed", value=30_000, wallet_id=rent)
    _rule(client, headers, priority=3, method="fixed", value=10_000, wallet_id=school)
    expected = [(25_000, None), (0, "per_transfer_limit"), (10_000, None)]

    with _verified_limits(pg_session_factory, per_transfer_cap_kobo=26_000):
        preview = _preview(client, headers)
        assert preview["blockers"] == []
        assert _outcome(preview) == expected
        run_once(pg_session_factory, _StubEmailProvider(), batch_size=20)

    listing = client.get("/api/v1/splits", headers=headers).json()
    assert listing["total"] == 1
    assert listing["items"][0]["status"] == "partially_completed"
    detail = client.get(f"/api/v1/splits/{listing['items'][0]['id']}", headers=headers).json()
    assert _outcome(detail) == expected
    assert [item["status"] for item in detail["items"]] == ["success", "skipped", "success"]
    assert detail["salary_balance_kobo"] == 65_000

    [notification] = _split_notifications(pg_session_factory)
    assert (notification.type, notification.amount_kobo) == ("split_partial", 30_000)
    assert notification.transaction_id == f"salary-{payment_id}"
    feed = client.get("/api/v1/notifications", headers=headers)
    assert feed.status_code == 200, feed.text
    assert "split_partial" in [item["type"] for item in feed.json()["items"]]


def test_daily_cap_counts_only_the_rules_that_are_paid(split_api, pg_session_factory):  # noqa: F811
    client, _user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "daily")
    rent, school = _wallet(client, headers), _wallet(client, headers, "School")
    _rule(client, headers, priority=2, method="fixed", value=20_000, wallet_id=rent)
    _rule(client, headers, priority=3, method="fixed", value=15_000, wallet_id=school)

    with _verified_limits(pg_session_factory, daily_cap_kobo=40_000):
        preview = _preview(client, headers)
        run = client.post(
            RUN,
            headers=headers | {"Idempotency-Key": "daily-run"},
            json={"salary_payment_id": str(payment_id), "confirm": True},
        )
    assert run.status_code == 200, run.text
    assert _outcome(preview) == _outcome(run.json())
    assert _outcome(run.json()) == [(25_000, None), (0, "daily_limit"), (15_000, None)]


def test_automatic_run_that_can_pay_no_rule_is_recorded_and_reported(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "none-auto")
    rent = _wallet(client, headers)
    _rule(client, headers, priority=2, method="fixed", value=200_000, wallet_id=rent)

    with _verified_limits(pg_session_factory, monthly_cap_kobo=20_000):
        run_once(pg_session_factory, _StubEmailProvider(), batch_size=20)
        # A repeated delivery of the job adds neither a run nor a notification.
        with pg_session_factory() as session:
            job = session.scalar(select(Job).where(Job.job_type == "execute_split"))
            job.status = "pending"
            session.commit()
        run_once(pg_session_factory, _StubEmailProvider(), batch_size=20)

    listing = client.get("/api/v1/splits", headers=headers).json()
    assert listing["total"] == 1
    assert listing["items"][0]["status"] == "failed"
    assert listing["items"][0]["completed_at"] is not None
    detail = client.get(f"/api/v1/splits/{listing['items'][0]['id']}", headers=headers).json()
    assert _outcome(detail) == [(0, "monthly_limit"), (0, "insufficient_funds")]
    assert [item["status"] for item in detail["items"]] == ["skipped", "skipped"]
    assert _salary_balance(pg_session_factory, user.id) == 100_000
    with pg_session_factory() as session:
        assert (
            session.scalar(
                select(LedgerTransaction).where(LedgerTransaction.event_type == "wallet_allocation")
            )
            is None
        )
    [notification] = _split_notifications(pg_session_factory)
    assert (notification.type, notification.amount_kobo) == ("split_skipped", 100_000)
    assert notification.transaction_id == f"salary-{payment_id}"

    # The salary is now split as a leftover balance.
    again = _preview(client, headers)
    assert again["source"] == "balance"
    assert again["base_amount_kobo"] == 100_000
    assert [item["allocated_kobo"] for item in again["items"]] == [25_000, 0]


def test_run_now_records_a_run_that_pays_nothing_once(
    split_api,  # noqa: F811
    pg_session_factory,
):
    client, user, headers, _settings = split_api
    _wallet_id, payment_id = _prepare(split_api, pg_session_factory, "none-manual")
    body = {"salary_payment_id": str(payment_id), "confirm": True}

    with _verified_limits(pg_session_factory, per_transfer_cap_kobo=24_000):
        preview = client.post(PREVIEW, headers=headers, json={}).json()
        assert preview["blockers"] == []
        first = client.post(RUN, headers=headers | {"Idempotency-Key": "none"}, json=body)
        assert first.status_code == 200, first.text
        repeat = client.post(RUN, headers=headers | {"Idempotency-Key": "none"}, json=body)

        # A leftover-balance run that would pay nothing is refused and records nothing.
        balance = _preview(client, headers)
        assert balance["blockers"] == ["NO_ALLOCATIONS"]
        assert _outcome(balance) == [(0, "per_transfer_limit")]
        refused = client.post(
            RUN,
            headers=headers | {"Idempotency-Key": "none-balance"},
            json={"plan_token": balance["plan_token"], "confirm": True},
        )

    assert first.json()["execution"]["status"] == "failed"
    assert _outcome(first.json()) == _outcome(preview) == [(0, "per_transfer_limit")]
    assert repeat.json()["execution"]["id"] == first.json()["execution"]["id"]
    assert refused.json()["error"]["code"] == "NO_ALLOCATIONS"
    assert _count(pg_session_factory, SplitExecution) == 1
    assert _salary_balance(pg_session_factory, user.id) == 100_000
    assert len(_split_notifications(pg_session_factory)) == 1


@pytest.mark.parametrize(
    ("cap", "reason"),
    [("daily_cap_kobo", "daily_limit"), ("monthly_cap_kobo", "monthly_limit")],
)
@pytest.mark.parametrize("trigger", ["automatic", "manual"])
def test_limits_accumulate_across_the_runs_of_separate_payments(
    split_api,  # noqa: F811
    pg_session_factory,
    trigger,
    cap,
    reason,
):
    client, user, headers, _settings = split_api
    _wallet_id, first = _prepare(split_api, pg_session_factory, "accumulate-one")
    second = _salary(client, headers, pg_session_factory, "accumulate-two", 100_000)

    # Room for one 25,000 allocation, not two.
    with _verified_limits(pg_session_factory, **{cap: 40_000}):
        if trigger == "automatic":
            run_once(pg_session_factory, _StubEmailProvider(), batch_size=20)
        else:
            for payment_id in (first, second):
                response = client.post(
                    RUN,
                    headers=headers | {"Idempotency-Key": f"accumulate-{payment_id}"},
                    json={"salary_payment_id": str(payment_id), "confirm": True},
                )
                assert response.status_code == 200, response.text

    listing = client.get("/api/v1/splits", headers=headers).json()
    assert [run["salary_payment_id"] for run in listing["items"]] == [str(second), str(first)]
    outcomes = [
        _outcome(client.get(f"/api/v1/splits/{run['id']}", headers=headers).json())
        for run in listing["items"]
    ]
    assert outcomes == [[(0, reason)], [(25_000, None)]]
    assert _salary_balance(pg_session_factory, user.id) == 175_000
