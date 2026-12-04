"""Typed Hexagonal Ports (Protocols) decoupling core logic from infrastructure."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

from rspm_voice_noc.domain.models import (
    CertInAuditRecord,
    EccCurve,
    EsLogEntry,
    HitlTier,
    HsmCertificateStatus,
    SignedReleaseResult,
    StagedProfileDiff,
    TcaTemplate,
)


@runtime_checkable
class SmdpProvisioningPort(Protocol):
    """Port for GSMA SGP.22/32 SM-DP+ & eIM transaction telemetry and release."""

    def query_logs(
        self,
        circle: str | None = None,
        vendor: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[EsLogEntry]:
        """Query ES2+/ES9+/eIM transaction logs."""
        ...

    def release_profile_order(self, staging_id: str, target_template_id: str) -> str:
        """Simulate or trigger ES2+ profile release, returning an order ID."""
        ...


@runtime_checkable
class TcaTemplatePort(Protocol):
    """Port for TCA v3.3 template management and sandbox diff staging."""

    def list_templates(self) -> list[TcaTemplate]:
        """List available TCA base and regional templates."""
        ...

    def get_template(self, template_id: str) -> TcaTemplate:
        """Retrieve a specific template by ID."""
        ...

    def stage_clone_diff(
        self,
        source_template_id: str,
        target_circle: str,
        target_vendor: str,
        target_curve: EccCurve,
    ) -> StagedProfileDiff:
        """Clone a template into sandbox with updated regional/vendor/ECC overlays."""
        ...

    def get_staged_diff(self, staging_id: str) -> StagedProfileDiff:
        """Fetch an existing staged diff."""
        ...

    def mark_staged_released(self, staging_id: str) -> StagedProfileDiff:
        """Transition a staged diff to RELEASED."""
        ...


@runtime_checkable
class CryptoVaultPort(Protocol):
    """Port for HSM (PKCS#11), PKCS#12, and Cloud KMS cryptographic operations."""

    def check_certificates(self, vendor: str | None = None) -> list[HsmCertificateStatus]:
        """Inspect keystore certificates and mTLS validity."""
        ...

    def sign_staged_payload(
        self,
        diff: StagedProfileDiff,
        es2_order_id: str,
    ) -> SignedReleaseResult:
        """Sign canonical staged diff digest using the configured ECC keystore."""
        ...


@runtime_checkable
class AuditLogPort(Protocol):
    """Port for CERT-In compliant tamper-evident audit logging."""

    def append(
        self,
        correlation_id: str,
        actor: str,
        tier: HitlTier,
        action: str,
        outcome: str,
        details: dict[str, Any],
    ) -> CertInAuditRecord:
        """Append a hash-chained audit record."""
        ...

    def list_records(self, limit: int = 100) -> list[CertInAuditRecord]:
        """List recent audit records in chronological order."""
        ...

    def verify_chain(self) -> bool:
        """Verify cryptographic integrity of the entire audit chain."""
        ...


@runtime_checkable
class LiveVoiceSessionPort(Protocol):
    """Port abstracting a bidirectional Gemini Live session for deterministic testing."""

    async def send_audio(self, pcm_bytes: bytes) -> None:
        """Send 16kHz PCM little-endian mono audio chunk."""
        ...

    async def send_text(self, text: str) -> None:
        """Send real-time text prompt/turn."""
        ...

    async def send_tool_response(
        self,
        call_id: str,
        name: str,
        response: dict[str, Any],
    ) -> None:
        """Return tool execution payload to the live model."""
        ...

    def receive_events(self) -> AsyncIterator[dict[str, Any]]:
        """Yield normalized live events (audio, transcript, interrupted, tool_call, idle)."""
        ...
