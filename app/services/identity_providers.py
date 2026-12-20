"""Provider boundary for identity and mobile verification.

The MOCK adapters are the only operational providers. A Surepass sandbox
placeholder fails closed until authorized credentials and a documented vendor
contract are supplied. This module currently makes no identity-provider
network requests and defines no guessed Surepass endpoints or payloads.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from typing import Protocol


class ProviderUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class IdentityProviderResult:
    provider: str
    provider_reference: str
    status: str
    metadata: dict
    is_mock: bool
    stable_subject_reference: str | None = None


class IdentityProvider(Protocol):
    name: str

    def start(self, *, identity_type: str, purpose: str) -> IdentityProviderResult: ...


class MockIdentityProvider:
    name = "MOCK"

    def start(self, *, identity_type: str, purpose: str) -> IdentityProviderResult:
        del purpose
        return IdentityProviderResult(
            provider=self.name,
            provider_reference="mock-" + secrets.token_urlsafe(18),
            status="PENDING",
            metadata={
                "mode": "MOCK",
                "identity_type": identity_type,
                "notice": "Synthetic test request; not a government identity verification.",
            },
            is_mock=True,
        )


class SurepassSandboxProvider:
    """Non-operational placeholder; fail closed pending an approved contract."""
    name = "SUREPASS_SANDBOX"

    def start(self, *, identity_type: str, purpose: str) -> IdentityProviderResult:
        del identity_type, purpose
        raise ProviderUnavailable(
            "Surepass sandbox is not enabled: authorized credentials and its current documented integration contract are required"
        )


class OTPProvider(Protocol):
    name: str

    def send_code(self, *, phone: str, code: str) -> str: ...


class MockOTPProvider:
    name = "MOCK"

    def send_code(self, *, phone: str, code: str) -> str:
        # This is a simulated transport. It deliberately neither logs nor
        # returns the OTP; tests inject a private capture transport.
        del phone, code
        return "SIMULATED"


def _production() -> bool:
    # Treat an unset or unknown deployment mode as production-safe. MOCK
    # adapters must be enabled only by an explicit local/test configuration.
    environment = os.getenv("RESQNET_ENVIRONMENT", "").strip().lower()
    return environment not in {"development", "dev", "test", "testing"}


def get_identity_provider() -> IdentityProvider:
    provider = os.getenv("RESQNET_IDENTITY_PROVIDER", "MOCK").strip().upper()
    if provider == "MOCK":
        if _production():
            raise ProviderUnavailable("MOCK identity verification is disabled in production")
        return MockIdentityProvider()
    if provider == "SUREPASS_SANDBOX":
        if _production():
            raise ProviderUnavailable("Surepass sandbox cannot be enabled in production")
        return SurepassSandboxProvider()
    raise ProviderUnavailable("Configured identity provider is not supported")


def get_otp_provider() -> OTPProvider:
    provider = os.getenv("RESQNET_OTP_PROVIDER", "MOCK").strip().upper()
    if provider == "MOCK":
        if _production():
            raise ProviderUnavailable("MOCK OTP delivery is disabled in production")
        return MockOTPProvider()
    raise ProviderUnavailable("Configured OTP provider is not implemented or authorized")
