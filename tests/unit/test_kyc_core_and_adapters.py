"""Unit tests for pure KYC types, Fernet PII crypto, phone validation, and Didit adapter."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError
from tests.fakes import FakeVerificationAdapter

from paysplit.adapters.verification.didit import DiditVerificationAdapter
from paysplit.adapters.verification.port import VerificationError
from paysplit.adapters.verification.router import VerificationRouter
from paysplit.common.logging import REDACTED, scrub_string, scrub_value
from paysplit.common.security import decrypt_pii, encrypt_pii, mask_identifier
from paysplit.core.kyc_types import (
    KycStatus,
    StepStatus,
    derive_next_action,
    derive_overall_status,
)
from paysplit.modules.kyc.schemas import StartKycRequest
from paysplit.modules.users.schemas import UpsertProfileRequest


def test_pii_encryption_roundtrip_and_masking() -> None:
    key = Fernet.generate_key().decode("utf-8")
    bvn = "22233344455"
    encrypted = encrypt_pii(bvn, key)
    assert bvn not in encrypted
    assert decrypt_pii(encrypted, key) == bvn
    assert mask_identifier(bvn) == "*******4455"
    assert mask_identifier("123") == "***"


def test_logging_scrubs_bvn_nin_and_11_digit_identifiers() -> None:
    raw = 'Submitting bvn="22233344455" and raw 12345678901'
    scrubbed = scrub_string(raw)
    assert "22233344455" not in scrubbed
    assert "12345678901" not in scrubbed
    assert REDACTED in scrubbed

    data = scrub_value({"bvn": "22233344455", "identifier_last4": "4455"})
    assert data["bvn"] == REDACTED
    assert data["identifier_last4"] == "4455"


def test_derive_overall_status_and_next_action() -> None:
    assert derive_overall_status(StepStatus.NOT_STARTED, StepStatus.NOT_STARTED) == (
        KycStatus.NOT_STARTED
    )
    assert derive_overall_status(StepStatus.ACTION_REQUIRED, StepStatus.NOT_STARTED) == (
        KycStatus.ACTION_REQUIRED
    )
    assert derive_overall_status(StepStatus.PASSED, StepStatus.NOT_STARTED) == (
        KycStatus.IN_PROGRESS
    )
    assert derive_overall_status(StepStatus.PASSED, StepStatus.PENDING_REVIEW) == (
        KycStatus.PENDING_REVIEW
    )
    assert derive_overall_status(StepStatus.PASSED, StepStatus.PASSED) == KycStatus.APPROVED
    assert derive_overall_status(StepStatus.PASSED, StepStatus.FAILED) == KycStatus.REJECTED

    assert derive_next_action(KycStatus.NOT_STARTED, "not_started", "not_started") == "start_kyc"
    assert (
        derive_next_action(KycStatus.ACTION_REQUIRED, "action_required", "not_started")
        == "submit_code"
    )
    assert derive_next_action(KycStatus.ACTION_REQUIRED, "pending", "not_started") == "restart_kyc"
    assert derive_next_action(KycStatus.IN_PROGRESS, "passed", "not_started") == "submit_liveness"
    assert (
        derive_next_action(KycStatus.PENDING_REVIEW, "passed", "pending_review")
        == "await_verification"
    )
    assert derive_next_action(KycStatus.APPROVED, "passed", "passed") == "complete"


def test_phone_validation_normalizes_nigerian_numbers_and_rejects_invalid() -> None:
    req_e164 = UpsertProfileRequest(country="ng", phone="+2348031234567")
    assert req_e164.country == "NG"
    assert req_e164.phone == "+2348031234567"

    req_local = UpsertProfileRequest(country="NG", phone="08031234567")
    assert req_local.phone == "+2348031234567"

    with pytest.raises(ValidationError):
        UpsertProfileRequest(country="NG", phone="12345")

    with pytest.raises(ValidationError):
        UpsertProfileRequest(country="NG", phone="+14155552671")


def test_start_kyc_request_rejects_non_11_digit_identifier() -> None:
    req = StartKycRequest(id_type="bvn", identifier="22233344455")
    assert req.identifier == "22233344455"

    with pytest.raises(ValidationError):
        StartKycRequest(id_type="bvn", identifier="2223334445A")

    with pytest.raises(ValidationError):
        StartKycRequest(id_type="nin", identifier="12345")


def test_verification_router_routes_ng_and_rejects_unsupported_country() -> None:
    fake = FakeVerificationAdapter()
    router = VerificationRouter({"NG": fake})
    assert router.get_provider("ng") is fake
    assert router.supported_countries() == ("NG",)

    with pytest.raises(VerificationError) as exc_info:
        router.get_provider("US")
    assert exc_info.value.code == "UNSUPPORTED_COUNTRY"
    assert exc_info.value.status_code == 422


def test_didit_adapter_httpx_and_hmac_verification() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v3/session/didit_sess_1/decision/"
        return httpx.Response(200, json={"session_id": "didit_sess_1", "status": "Approved"})

    adapter = DiditVerificationAdapter(
        api_key="key-123",
        webhook_secret="whsec-123",
        client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )

    status_res = adapter.get_status(provider_reference="didit_sess_1")
    assert status_res.overall_status == KycStatus.APPROVED

    code_res = adapter.submit_code(provider_reference="didit_sess_1", code="123456")
    assert code_res.verified is True

    # Raw-body X-Signature and canonical-JSON X-Signature-V2
    raw_obj = {"session_id": "didit_sess_1", "status": "Approved"}
    body = json.dumps(raw_obj, indent=2).encode("utf-8")
    sig_raw = hmac.new(b"whsec-123", body, hashlib.sha256).hexdigest()
    canonical = json.dumps(
        raw_obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    sig_v2 = hmac.new(b"whsec-123", canonical, hashlib.sha256).hexdigest()

    assert adapter.verify_webhook_signature(raw_body=body, signature=sig_raw) is True
    assert adapter.verify_webhook_signature(raw_body=body, signature=f"sha256={sig_raw}") is True
    assert adapter.verify_webhook_signature(raw_body=body, signature=sig_v2) is True
    assert adapter.verify_webhook_signature(raw_body=body, signature="bad-sig") is False
    assert adapter.verify_webhook_signature(raw_body=body, signature=None) is False

    parsed_wh = adapter.parse_webhook(
        payload={
            "webhook_id": "wh_didit_1",
            "webhook_type": "status.updated",
            "session_id": "didit_sess_1",
            "status": "Approved",
        }
    )
    standalone_event = adapter.parse_webhook(
        payload={
            "status": "Approved",
            "request_id": "req_lookup",
            "reference_id": "req_lookup",
        }
    )
    assert not standalone_event.provider_reference

    assert parsed_wh.provider == "didit"
    assert parsed_wh.event_key == "wh_didit_1"
    assert parsed_wh.event_type == "status.updated"
    assert parsed_wh.provider_reference == "didit_sess_1"
    assert parsed_wh.identity_status is None
    assert parsed_wh.liveness_status == StepStatus.PASSED.value
    assert parsed_wh.overall_status == KycStatus.APPROVED


def test_mask_identifier_zero_visible_and_pending_next_action() -> None:
    assert mask_identifier("22233344455", visible_digits=0) == "***********"
    assert mask_identifier("22233344455", visible_digits=-2) == "***********"
    assert (
        derive_next_action(KycStatus.IN_PROGRESS, StepStatus.PENDING, StepStatus.NOT_STARTED)
        == "await_verification"
    )


def test_didit_adapter_error_mapping_non_json_and_webhook_statuses() -> None:
    unconfigured = DiditVerificationAdapter(api_key="", webhook_secret="")
    with pytest.raises(VerificationError) as exc_cfg:
        unconfigured.start_kyc(
            user_id="u1",
            id_type="nin",
            identifier="22233344455",
            first_name="Ada",
            last_name="Okafor",
            selfie_image="data:image/png;base64,dGVzdA==",
        )
    assert exc_cfg.value.code == "KYC_PROVIDER_NOT_CONFIGURED"
    assert exc_cfg.value.status_code == 503

    def _error_handler(request: httpx.Request) -> httpx.Response:
        if "timeout" in str(request.url):
            raise httpx.ReadTimeout("timed out", request=request)
        if "transport" in str(request.url):
            raise httpx.ConnectError("conn failed", request=request)
        if "badjson" in str(request.url):
            return httpx.Response(200, content=b"<html>oops</html>")
        if "badreq" in str(request.url):
            return httpx.Response(422, json={"detail": "invalid"})
        return httpx.Response(500, json={"detail": "server error"})

    for suffix, expected_code, expected_status in [
        ("timeout", "KYC_PROVIDER_TIMEOUT", 504),
        ("transport", "KYC_PROVIDER_UNAVAILABLE", 503),
        ("badjson", "KYC_PROVIDER_ERROR", 502),
        ("badreq", "KYC_VERIFICATION_FAILED", 400),
        ("server", "KYC_PROVIDER_UNAVAILABLE", 503),
    ]:
        client = httpx.Client(transport=httpx.MockTransport(_error_handler))
        adapter = DiditVerificationAdapter(
            api_key="k",
            webhook_secret="s",
            base_url=f"https://example.test/{suffix}",
            client=client,
        )
        with pytest.raises(VerificationError) as exc_err:
            adapter.get_status(provider_reference="ref_1")
        assert exc_err.value.code == expected_code
        assert exc_err.value.status_code == expected_status

    declined = adapter.parse_webhook(
        payload={"webhook_id": "w1", "session_id": "s1", "status": "Declined"}
    )
    assert declined.overall_status == KycStatus.REJECTED
    reverify = adapter.parse_webhook(
        payload={"webhook_id": "w2", "session_id": "s1", "status": "Kyc Expired"}
    )
    assert reverify.overall_status == KycStatus.REVERIFICATION_REQUIRED
    for status in ("Resubmitted", "Expired", "Abandoned"):
        redo = adapter.parse_webhook(payload={"session_id": "s1", "status": status})
        assert redo.overall_status == KycStatus.ACTION_REQUIRED, status
        assert redo.failure_reason


_FULL = {"identification_number": "full_match", "full_name": "full_match"}


@pytest.mark.parametrize(
    "id_type, service, identifier_field",
    [
        ("bvn", "nga_bank_verification_number", "bvn"),
        ("nin", "nga_national_id_facial", "national_id"),
    ],
)
@pytest.mark.parametrize(
    "status,match,validations,expected_status",
    [
        ("Approved", "full_match", _FULL, KycStatus.APPROVED),
        ("Declined", "no_match", {}, KycStatus.REJECTED),
        ("In Review", "partial_match", _FULL | {"full_name": "no_match"}, "action_required"),
        # The number alone, without a confirmed name, never passes.
        ("Approved", "full_match", {"identification_number": "full_match"}, "action_required"),
        ("Approved", "full_match", _FULL | {"full_name": "partial_match"}, "action_required"),
        ("In Review", None, {}, "action_required"),
    ],
)
def test_didit_nigeria_multipart(
    id_type, service, identifier_field, status, match, validations, expected_status
):
    from email.parser import BytesParser
    from email.policy import default

    calls = []

    def handler(request):
        assert request.method == "POST"
        assert request.headers["x-api-key"] == "sandbox"
        header = f"Content-Type: {request.headers['content-type']}\r\n\r\n"
        message = BytesParser(policy=default).parsebytes(header.encode() + request.content)
        assert message.get_content_type() == "multipart/form-data"
        parts = {
            part.get_param("name", header="content-disposition"): part
            for part in message.iter_parts()
        }
        calls.append(request.url.path)
        if request.url.path == "/v3/passive-liveness/":
            assert set(parts) == {"user_image", "save_api_request"}
            assert parts["save_api_request"].get_content() == "false"
            # The live check runs on the selfie that was matched to the identity photo.
            assert parts["user_image"].get_payload(decode=True) == b"test selfie"
            return httpx.Response(200, json={"liveness": {"status": "Approved"}})
        assert request.url.path == "/v3/database-validation/"
        selfie = parts.pop("selfie")
        assert selfie.get_filename() == "selfie.png"
        assert selfie.get_content_type() == "image/png"
        assert selfie.get_payload(decode=True) == b"test selfie"
        assert {name: part.get_content() for name, part in parts.items()} == {
            "issuing_state": "NGA",
            "services": service,
            identifier_field: "00000000001",
            "first_name": "Ada",
            "last_name": "Okafor",
            "vendor_data": "customer",
            "save_api_request": "false",
        }
        return httpx.Response(
            200,
            json={
                "request_id": "req_lookup",
                "database_validation": {
                    "status": status,
                    "match_type": match,
                    "validations": validations,
                },
            },
        )

    adapter = DiditVerificationAdapter(
        api_key="sandbox",
        webhook_secret="secret",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = adapter.start_kyc(
        user_id="customer",
        id_type=id_type,
        identifier="00000000001",
        first_name="Ada",
        last_name="Okafor",
        selfie_image="data:image/png;base64,dGVzdCBzZWxmaWU=",
    )
    assert result.provider_reference is None
    assert result.overall_status == expected_status
    assert len(calls) == (2 if expected_status == KycStatus.APPROVED else 1)


@pytest.mark.parametrize("id_type", ["bvn", "nin"])
@pytest.mark.parametrize(
    "selfie",
    [None, "data:image/png;base64," + base64.b64encode(b"x" * 2_000_001).decode()],
    ids=["missing", "oversized"],
)
def test_didit_requires_a_usable_selfie_before_contacting_provider(id_type, selfie):
    def handler(request):
        pytest.fail("A lookup without a usable selfie must not reach Didit")

    adapter = DiditVerificationAdapter(
        api_key="sandbox",
        webhook_secret="secret",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    with pytest.raises(VerificationError) as error:
        adapter.start_kyc(
            user_id="customer",
            id_type=id_type,
            identifier="00000000001",
            first_name="Ada",
            last_name="Okafor",
            selfie_image=selfie,
        )
    assert error.value.code == "KYC_INVALID_SELFIE"
    assert error.value.status_code == 422
