"""Core Pydantic domain models for SGP.22/32, TCA v3.3, Crypto, and CERT-In Audits."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EccCurve(StrEnum):
    """Supported elliptic curves per GSMA SGP.22/32 & SAS-SM."""

    NIST_P256 = "secp256r1"
    BRAINPOOL_P256R1 = "brainpoolP256r1"


class SgpMode(StrEnum):
    """GSMA Remote SIM Provisioning mode."""

    SGP22_CONSUMER = "SGP.22"
    SGP32_IOT = "SGP.32"


class HitlTier(StrEnum):
    """3-Tier Human-in-the-Loop permission tiers."""

    TIER1_AUTO_READ = "TIER1_AUTO_READ"
    TIER2_SPOKEN_READBACK_STAGE = "TIER2_SPOKEN_READBACK_STAGE"
    TIER3_HARD_MFA_SIGN = "TIER3_HARD_MFA_SIGN"


class StagedStatus(StrEnum):
    """Lifecycle status of a staged TCA profile modification."""

    AWAITING_HITL_MFA = "AWAITING_HITL_MFA"
    SIGNED = "SIGNED"
    RELEASED = "RELEASED"


class EsLogEntry(BaseModel):
    """Single ES2+/ES9+/eIM transaction log record (raw or scrubbed)."""

    model_config = ConfigDict(frozen=True)

    log_id: str
    timestamp_utc: datetime
    interface: str
    sgp_mode: SgpMode
    circle: str
    vendor: str
    euicc_os_version: str
    status: str
    error_code: str | None = None
    error_detail: str
    subscriber_ref: str
    template_id: str


class TcaTemplate(BaseModel):
    """TCA v3.3 Interoperable Profile Package (IPP) template metadata."""

    model_config = ConfigDict(frozen=True)

    template_id: str
    name: str
    circle: str
    vendor: str
    sgp_mode: SgpMode
    tca_version: str = "3.3"
    ecc_curve: EccCurve
    asn1_profile_type: str
    base_package: str
    overlay_params: dict[str, str] = Field(default_factory=dict)


class StagedProfileDiff(BaseModel):
    """Sandbox-staged TCA template change awaiting spoken read-back and Tier-3 MFA."""

    model_config = ConfigDict(frozen=True)

    staging_id: str
    source_template_id: str
    target_template_id: str
    target_circle: str
    target_vendor: str
    previous_curve: EccCurve
    new_curve: EccCurve
    asn1_changes: dict[str, Any]
    diff_summary: str
    diff_sha256: str
    status: StagedStatus = StagedStatus.AWAITING_HITL_MFA
    created_at_utc: datetime


class HsmCertificateStatus(BaseModel):
    """HSM / PKCS#12 certificate health and GSMA CI mTLS readiness."""

    model_config = ConfigDict(frozen=True)

    cert_alias: str
    keystore_type: str
    ecc_curve: EccCurve
    issuer: str
    expires_at_utc: datetime
    days_remaining: int
    mtls_compliant: bool
    warning: str | None = None


class HitlApprovalToken(BaseModel):
    """Single-use out-of-band MFA approval token bound to a staged diff hash."""

    model_config = ConfigDict(frozen=True)

    token_id: str
    staging_id: str
    diff_sha256: str
    approver_id: str
    issued_at_utc: datetime
    expires_at_utc: datetime


class SignedReleaseResult(BaseModel):
    """Cryptographic signature and simulated ES2+ release confirmation."""

    model_config = ConfigDict(frozen=True)

    staging_id: str
    target_template_id: str
    diff_sha256: str
    signature_hex: str
    signing_curve: EccCurve
    keystore_used: str
    es2_release_order_id: str
    released_at_utc: datetime


class CertInAuditRecord(BaseModel):
    """Tamper-evident CERT-In (2022) compliant audit log record."""

    model_config = ConfigDict(frozen=True)

    seq: int
    event_id: str
    timestamp_utc: str
    timestamp_ist: str
    correlation_id: str
    actor: str
    tier: HitlTier
    action: str
    outcome: str
    details: dict[str, Any]
    prev_hash: str
    entry_hash: str


class DryRunEvaluation(BaseModel):
    """Pre-flight dry-run evaluation of a candidate TCA template before staging."""

    model_config = ConfigDict(frozen=True)

    template_id: str
    passed: bool
    score: int
    checks: list[str]
    rejection_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ReasoningStep(BaseModel):
    """Single traceable Think -> Act -> Observe -> Verify agent reasoning step."""

    model_config = ConfigDict(frozen=True)

    step_no: int
    phase: str
    hypothesis: str
    tool_used: str
    observation: str
    decision: str


class AutonomousInvestigationReport(BaseModel):
    """Structured multi-step investigation, blast-radius, dry-run, and recovery plan."""

    model_config = ConfigDict(frozen=True)

    investigation_id: str
    goal: str
    scenario_detected: str
    recommended_action: str
    blast_radius_summary: str
    compound_risks: list[str] = Field(default_factory=list)
    steps: list[ReasoningStep]
    candidates_evaluated: list[DryRunEvaluation]
    staged_diff: StagedProfileDiff | None = None
    executive_summary: str
    created_at_utc: datetime
