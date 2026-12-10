"""Admin test pay-ins under Paystack: test key and non-production only, never real payouts."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker
from tests.conftest import make_test_settings
from tests.integration.test_salary_collection import _auth_headers, _create_user, _StubEmailProvider

from paysplit.adapters.payment.paystack import PaystackPaymentAdapter
from paysplit.adapters.payment.port import PaymentProviderError
from paysplit.core.ledger_rules import AccountType
from paysplit.main import create_app
from paysplit.modules.audit.models import AuditLog
from paysplit.modules.auth.models import User
from paysplit.modules.collection_accounts.models import CollectionAccount
from paysplit.modules.ledger import service as ledger_service
from paysplit.modules.ledger.models import LedgerAccount
from paysplit.modules.salary.models import SalaryPayment, SimulatedPayIn
from paysplit.modules.splits import service as split_service
from paysplit.modules.splits.models import (
    BeneficiaryTransfer,
    FundingMode,
    SplitExecution,
    TransferAttempt,
)
from paysplit.modules.webhooks.service import ingest_payment_event
from paysplit.worker import Job, run_once

BASE = "/api/v1/admin/simulated-pay-ins"
ACCOUNT_NUMBER = "9912345678"


class _VerifiedFundsSession(Session):
    """Reports a verified_funds database; the real funding mode row cannot be changed."""

    def get(self, entity, ident, **kwargs):  # type: ignore[override]
        if entity is FundingMode:
            return FundingMode(id=1, mode="verified_funds")
        return super().get(entity, ident, **kwargs)


class _Paystack:
    """Stands in for api.paystack.co and records what was asked of it."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        if request.url.path == "/bank":
            bank = {"name": "Guaranty Trust Bank", "code": "058", "active": True}
            return httpx.Response(200, json={"status": True, "data": [bank]})
        if request.url.path == "/transferrecipient":
            return httpx.Response(200, json={"status": True, "data": {"recipient_code": "RCP_1"}})
        if request.url.path == "/transfer":
            body = json.loads(request.content)
            data = {"id": 7, "status": "success", "reference": body["reference"]}
            return httpx.Response(200, json={"status": True, "data": data})
        return httpx.Response(401)


def _adapter(
    upstream: _Paystack, *, key: str = "sk_test_x", app_env: str = "test"
) -> PaystackPaymentAdapter:
    return PaystackPaymentAdapter(
        secret_key=key,
        app_env=app_env,
        resolve_accounts_locally=True,
        client=httpx.Client(transport=httpx.MockTransport(upstream)),
    )


def _settings(funding: str, **overrides):
    values = {"PAYMENT_PROVIDER": "paystack", "PAYSTACK_SECRET_KEY": "sk_test_x"}
    return make_test_settings(**(values | {"PAYOUT_FUNDING_MODE": funding} | overrides))


class _Scenario:
    def __init__(self, client, app, factory, upstream, admin, customer) -> None:
        self.client = client
        self.app = app
        self.factory = factory
        self.upstream = upstream
        self.customer = customer
        secret = app.state.settings.JWT_SECRET
        self.admin = _auth_headers(admin, secret)
        self.owner = _auth_headers(customer, secret)

    def submit(self, amount_kobo: int = 100_000, key: str = "k1", delay: int = 0):
        return self.client.post(
            BASE,
            headers=self.admin | {"Idempotency-Key": key},
            json={
                "customer_id": str(self.customer.id),
                "amount_kobo": amount_kobo,
                "delay_seconds": delay,
            },
        )

    def work(self, provider: PaystackPaymentAdapter | None = None) -> None:
        run_once(
            self.factory,
            _StubEmailProvider(),
            batch_size=20,
            simulator_enabled=True,
            account_provider=self.app.state.payment_provider,
            transfer_provider=provider,
        )

    def salary_balance(self) -> int:
        with self.factory() as session:
            return session.scalar(
                select(LedgerAccount.cached_balance).where(
                    LedgerAccount.user_id == self.customer.id,
                    LedgerAccount.account_type == "salary",
                )
            )

    def rules(self, *, payout: bool = True) -> None:
        """A 250 naira wallet rule and, unless `payout` is off, a 200 naira beneficiary rule."""
        wallet = self.client.post(
            "/api/v1/wallets",
            headers=self.owner,
            json={"name": "Emergency", "category": "emergency"},
        ).json()
        beneficiary = self.client.post(
            "/api/v1/beneficiaries",
            headers=self.owner,
            json={
                "name": "Rent Person",
                "category": "rent",
                "bank_code": "058",
                "bank_name": "Guaranty Trust Bank",
                "account_number": "0123456789",
            },
        )
        assert beneficiary.status_code == 201, beneficiary.text
        planned = [(1, {"destination_type": "wallet", "wallet_id": wallet["id"]}, 25_000)]
        if payout:
            target = {"destination_type": "beneficiary", "beneficiary_id": beneficiary.json()["id"]}
            planned.append((2, target, 20_000))
        for priority, destination, value in planned:
            rule = self.client.post(
                "/api/v1/rules",
                headers=self.owner,
                json={"name": f"Rule {priority}", "method": "fixed", "value": value}
                | {"priority": priority}
                | destination,
            )
            assert rule.status_code == 201, rule.text
            activated = self.client.post(
                f"/api/v1/rules/{rule.json()['id']}/activate", headers=self.owner
            )
            assert activated.status_code == 200, activated.text


@pytest.fixture()
def make_scenario(pg_session_factory, monkeypatch):
    clients: list[TestClient] = []

    def _make(funding: str) -> _Scenario:
        settings = _settings(funding)
        # The worker and the split service read the process settings, not the app's.
        for target in (
            "paysplit.common.config.get_settings",
            "paysplit.modules.splits.service.get_settings",
            "paysplit.modules.splits.transfers.get_settings",
        ):
            monkeypatch.setattr(target, lambda: settings)
        factory = (
            sessionmaker(**pg_session_factory.kw, class_=_VerifiedFundsSession)
            if funding == "verified_funds"
            else pg_session_factory
        )
        upstream = _Paystack()
        app = create_app(settings)
        app.state.session_factory = factory
        app.state.payment_provider = _adapter(upstream)
        admin = _create_user(factory, email="boss@example.com", kyc_approved=False)
        customer = _create_user(factory, email="customer@example.com")
        with factory() as session:
            session.execute(update(User).where(User.id == admin.id).values(role="admin"))
            admin.role = "admin"
            ledger = ledger_service.create_user_ledger_account(
                session, customer.id, AccountType.SALARY, currency="NGN"
            )
            session.add(
                CollectionAccount(
                    user_id=customer.id,
                    ledger_account_id=ledger.id,
                    provider="paystack",
                    account_number=ACCOUNT_NUMBER,
                    account_name="Ada Okafor",
                    bank_name="Test Bank",
                    status="active",
                    currency="NGN",
                )
            )
            session.commit()
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return _Scenario(client, app, factory, upstream, admin, customer)

    yield _make
    for client in clients:
        client.__exit__(None, None, None)
        client.app.state.engine.dispose()


_NOT_ALLOWED = (
    {
        "APP_ENV": "production",
        "PAYOUT_FUNDING_MODE": "verified_funds",
        "PAYSTACK_SECRET_KEY": "sk_test_x",
    },
    {
        "APP_ENV": "production",
        "PAYOUT_FUNDING_MODE": "verified_funds",
        "PAYSTACK_SECRET_KEY": "sk_live_x",
    },
    {"PAYSTACK_SECRET_KEY": "sk_live_x"},
    {"PAYSTACK_SECRET_KEY": ""},
    {"PAYSTACK_SECRET_KEY": " sk_test_x"},
    {"PAYSTACK_SECRET_KEY": "SK_TEST_x"},
    {"PAYSTACK_SECRET_KEY": "pk_test_x"},
)


@pytest.mark.parametrize("overrides", _NOT_ALLOWED)
def test_settings_refuse_everything_but_a_test_key_outside_production(overrides):
    assert make_test_settings(PAYMENT_PROVIDER="paystack", **overrides).test_pay_in_provider is None


def test_settings_say_which_provider_takes_test_pay_ins():
    for funding in ("simulator", "verified_funds"):
        assert _settings(funding).test_pay_in_provider == "paystack"
    assert make_test_settings(PAYMENT_PROVIDER="auto").test_pay_in_provider == "simulator"


@pytest.mark.parametrize(
    ("key", "app_env"),
    [("sk_test_x", "production"), ("sk_live_x", "development"), ("", "development")],
)
def test_adapter_neither_builds_nor_trusts_a_simulated_event(key, app_env):
    upstream = _Paystack()
    adapter = _adapter(upstream, key=key, app_env=app_env)
    assert not adapter.test_mode
    with pytest.raises(PaymentProviderError) as refused:
        adapter.simulate_pay_in(account_number=ACCOUNT_NUMBER, amount_kobo=1)
    assert refused.value.code == "SIMULATION_FORBIDDEN"

    forged = _adapter(upstream).simulate_pay_in(account_number=ACCOUNT_NUMBER, amount_kobo=1)
    # A sim_ reference is checked with Paystack like any other, which does not know it.
    with pytest.raises(PaymentProviderError):
        adapter.parse_pay_in_webhook(payload=forged.payload)
    assert upstream.paths == ([] if not key else [f"/transaction/verify/{_ref(forged)}"])


def _ref(simulated) -> str:
    return simulated.payload["data"]["reference"]


@pytest.mark.parametrize("overrides", _NOT_ALLOWED)
def test_endpoints_are_absent_and_credit_nothing(make_scenario, overrides):
    scenario = make_scenario("verified_funds")
    scenario.app.state.settings = make_test_settings(PAYMENT_PROVIDER="paystack", **overrides)

    assert scenario.client.get(f"{BASE}/customers", headers=scenario.admin).status_code == 404
    refused = scenario.submit()
    assert refused.status_code == 404
    assert refused.json()["error"]["code"] == "SIMULATOR_DISABLED"
    assert scenario.salary_balance() == 0
    with scenario.factory() as session:
        assert session.scalar(select(func.count()).select_from(SimulatedPayIn)) == 0


@pytest.mark.parametrize(
    ("key", "app_env"),
    [("sk_live_x", "development"), ("sk_test_x", "production"), ("", "development")],
)
def test_endpoints_also_require_a_test_adapter(make_scenario, key, app_env):
    scenario = make_scenario("verified_funds")
    scenario.app.state.payment_provider = _adapter(scenario.upstream, key=key, app_env=app_env)

    assert scenario.submit().status_code == 404
    assert scenario.salary_balance() == 0


@pytest.mark.parametrize("funding", ["simulator", "verified_funds"])
def test_test_pay_in_goes_through_ingestion_once_and_is_marked(make_scenario, funding):
    scenario = make_scenario(funding)
    listed = scenario.client.get(f"{BASE}/customers", headers=scenario.admin)
    assert [row["id"] for row in listed.json()] == [str(scenario.customer.id)]
    assert ACCOUNT_NUMBER not in listed.text and "customer@example.com" not in listed.text

    created = scenario.submit()
    assert created.status_code == 201, created.text
    reference = created.json()["reference"]
    assert (created.json()["status"], created.json()["split_status"]) == ("credited", "queued")
    assert ACCOUNT_NUMBER not in created.text
    assert scenario.submit().json()["duplicate"] is True
    replayed = scenario.client.post(f"{BASE}/{reference}/replay", headers=scenario.admin)
    assert replayed.json()["duplicate"] is True
    assert scenario.salary_balance() == 100_000
    # Signed and read back locally: Paystack is neither charged nor asked to verify.
    assert scenario.upstream.paths == []

    with scenario.factory() as session:
        payment = session.scalar(select(SalaryPayment))
        assert (payment.provider, payment.provider_reference) == (
            "paystack",
            f"paystack:sim_{reference}",
        )
        assert payment.funding_provenance == "simulated"
        assert payment.raw_metadata["source"] == "admin_test"
        assert (
            session.scalar(
                select(func.count()).select_from(Job).where(Job.job_type == "execute_split")
            )
            == 1
        )
        actions = set(session.scalars(select(AuditLog.action)))
        assert {"simulator.pay_in_registered", "simulator.pay_in_replayed"} <= actions
    detail = scenario.client.get(f"{BASE}/{reference}", headers=scenario.admin)
    assert detail.json()["salary_payment_id"] == str(payment.id)


def test_delayed_test_pay_in_is_delivered_by_the_worker(make_scenario, pg_session_factory):
    scenario = make_scenario("simulator")
    reference = scenario.submit(delay=60).json()["reference"]
    assert scenario.salary_balance() == 0
    now = datetime.now(UTC)
    with pg_session_factory() as session:
        session.execute(update(Job).where(Job.idempotency_key == reference).values(run_at=now))
        session.execute(update(SimulatedPayIn).values(scheduled_at=now))
        session.commit()

    scenario.work()

    assert scenario.salary_balance() == 100_000
    status = scenario.client.get(f"{BASE}/{reference}", headers=scenario.admin).json()["status"]
    assert status == "credited"


def test_split_of_a_test_pay_in_pays_through_paystack_test_mode(make_scenario):
    scenario = make_scenario("verified_funds")
    scenario.rules()
    assert scenario.submit().status_code == 201

    scenario.work(_adapter(scenario.upstream))
    scenario.work(_adapter(scenario.upstream))

    assert scenario.upstream.paths == ["/bank", "/transferrecipient", "/transfer"]
    assert scenario.salary_balance() == 55_000
    with scenario.factory() as session:
        run = session.scalar(select(SplitExecution))
        transfer = session.scalar(select(BeneficiaryTransfer))
        assert (run.status, transfer.status, transfer.provider) == (
            "successful",
            "success",
            "paystack",
        )


@pytest.mark.parametrize(
    ("key", "app_env"),
    [("sk_live_x", "development"), ("sk_test_x", "production"), ("sk_live_x", "production")],
)
def test_reserved_payout_of_test_money_is_never_sent_by_a_live_worker(make_scenario, key, app_env):
    scenario = make_scenario("verified_funds")
    scenario.rules()
    assert scenario.submit().status_code == 201
    # The split job reserves the payout; the dispatch job is left for the next pass.
    with scenario.factory() as session:
        payment_id = session.scalar(select(SalaryPayment.id))
        split_service.execute_split(session, payment_id=payment_id, trigger="automatic")
        session.execute(
            update(Job).where(Job.job_type == "execute_split").values(status="completed")
        )
        session.commit()
    assert scenario.salary_balance() == 55_000

    live = _Paystack()
    scenario.work(_adapter(live, key=key, app_env=app_env))

    assert live.paths == []
    assert scenario.salary_balance() == 75_000  # the reserve came back
    with scenario.factory() as session:
        transfer = session.scalar(select(BeneficiaryTransfer))
        assert transfer.status == "failed"
        assert "TEST_FUNDS_NOT_PAYABLE" in set(session.scalars(select(TransferAttempt.detail)))


def test_leftover_balance_from_a_test_pay_in_is_not_paid_out_live(make_scenario):
    scenario = make_scenario("verified_funds")
    # Split the test salary into a wallet only, so its remainder is plain salary balance.
    scenario.rules(payout=False)
    assert scenario.submit().status_code == 201
    scenario.work()
    assert scenario.salary_balance() == 75_000
    beneficiary = scenario.client.get("/api/v1/beneficiaries", headers=scenario.owner).json()
    rule = scenario.client.post(
        "/api/v1/rules",
        headers=scenario.owner,
        json={
            "name": "Rent",
            "destination_type": "beneficiary",
            "beneficiary_id": beneficiary["items"][0]["id"],
            "method": "fixed",
            "value": 20_000,
            "priority": 2,
        },
    ).json()
    scenario.client.post(f"/api/v1/rules/{rule['id']}/activate", headers=scenario.owner)
    preview = scenario.client.post("/api/v1/splits/preview", headers=scenario.owner, json={})
    assert preview.json()["source"] == "balance", preview.text
    run = scenario.client.post(
        "/api/v1/splits/run-now",
        headers=scenario.owner | {"Idempotency-Key": "balance"},
        json={"plan_token": preview.json()["plan_token"], "confirm": True},
    )
    assert run.status_code == 200, run.text

    live = _Paystack()
    scenario.work(_adapter(live, key="sk_live_x", app_env="development"))

    assert live.paths == []
    with scenario.factory() as session:
        assert session.scalar(select(BeneficiaryTransfer.status)) == "failed"


def test_test_salary_is_not_split_once_test_pay_ins_are_disallowed(make_scenario, monkeypatch):
    scenario = make_scenario("verified_funds")
    scenario.rules()
    assert scenario.submit().status_code == 201
    live = _settings("verified_funds", PAYSTACK_SECRET_KEY="sk_live_x")
    monkeypatch.setattr("paysplit.modules.splits.service.get_settings", lambda: live)

    scenario.work(_adapter(scenario.upstream))

    with scenario.factory() as session:
        assert split_service.payments_ready_to_split(session) == []
        assert session.scalar(select(func.count()).select_from(SplitExecution)) == 0
    preview = scenario.client.post("/api/v1/splits/preview", headers=scenario.owner, json={})
    assert "FUNDING_MODE_MISMATCH" in preview.json()["blockers"]
    assert scenario.salary_balance() == 100_000


def test_real_money_is_still_paid_by_a_live_worker(make_scenario):
    scenario = make_scenario("verified_funds")
    scenario.rules()
    adapter = _adapter(scenario.upstream)
    signed = adapter.simulate_pay_in(account_number=ACCOUNT_NUMBER, amount_kobo=100_000)
    # As a verified Paystack transfer would arrive: the same event without the sim_ reference.
    event = replace(
        adapter.parse_pay_in_webhook(payload=signed.payload),
        provider_reference="paystack:real-1",
    )
    with scenario.factory() as session:
        assert ingest_payment_event(session, event=event) == "credited"
        session.commit()
    live = _Paystack()
    provider = _adapter(live, key="sk_live_x", app_env="development")

    scenario.work(provider)
    scenario.work(provider)

    assert live.paths == ["/transferrecipient", "/transfer"]
