import pytest

from paysplit.adapters.payment.simulator import SimulatedPaymentAdapter


def test_transfer_timeout_after_accept_verifies_once() -> None:
    provider = SimulatedPaymentAdapter({"stable-ref": "timeout"})
    with pytest.raises(TimeoutError):
        provider.transfer(reference="stable-ref", amount_kobo=10, currency="NGN", routing={})
    result = provider.verify_transfer(reference="stable-ref")
    replay = provider.verify_transfer(reference="stable-ref")
    assert result.status == replay.status == "success"
    assert result.provider_transfer_id == replay.provider_transfer_id
    assert provider.accepted == {"stable-ref": "sim_stable-ref"}


def test_transfer_failure_and_delayed_confirmation_are_deterministic() -> None:
    provider = SimulatedPaymentAdapter({"bad": "failed", "later": "delayed"})
    failed = provider.transfer(reference="bad", amount_kobo=10, currency="NGN", routing={})
    delayed = provider.transfer(reference="later", amount_kobo=10, currency="NGN", routing={})
    confirmed = provider.verify_transfer(reference="later")
    assert failed.status == "failed"
    assert delayed.status == "processing"
    assert confirmed.status == "success"
