"""Country-based VerificationProvider router with international extension point (E2-S2, E2-S8)."""

from __future__ import annotations

from paysplit.adapters.verification.port import VerificationError, VerificationProvider


class VerificationRouter:
    """Selects a VerificationProvider adapter based on ISO 3166-1 alpha-2 country code.

    Extension Point (E2-S8):
        Nigeria ("NG") is wired to DiditVerificationAdapter in v1.
        To support additional countries in v2, implement `VerificationProvider`
        (e.g., SmileID or Sumsub) and register it via `register_adapter(country, adapter)`
        or pass it into `adapters` at startup.
    """

    def __init__(self, adapters: dict[str, VerificationProvider] | None = None) -> None:
        self._adapters: dict[str, VerificationProvider] = {
            code.upper(): provider for code, provider in (adapters or {}).items()
        }

    def register_adapter(self, country_code: str, provider: VerificationProvider) -> None:
        """Register or override a verification adapter for an ISO country code."""
        self._adapters[country_code.upper()] = provider

    def get_provider(self, country_code: str) -> VerificationProvider:
        """Return the VerificationProvider for `country_code`, or raise 422."""
        normalized = country_code.strip().upper()
        provider = self._adapters.get(normalized)
        if provider is None:
            raise VerificationError(
                code="UNSUPPORTED_COUNTRY",
                message=f"KYC verification is not yet supported for country '{normalized}'.",
                status_code=422,
            )
        return provider

    def get_provider_by_name(self, provider_name: str) -> VerificationProvider | None:
        """Look up a registered adapter by its `provider_name` (used by webhooks)."""
        for provider in self._adapters.values():
            if provider.provider_name == provider_name:
                return provider
        return None

    def supported_countries(self) -> tuple[str, ...]:
        """Return tuple of supported ISO country codes."""
        return tuple(sorted(self._adapters.keys()))
