"""3-Tier HITL Policy Engine with Diff-Hash Bound Out-of-Band MFA Tokens."""

from __future__ import annotations

import hmac
import secrets
import threading
from collections import OrderedDict
from datetime import UTC, datetime, timedelta

from rspm_voice_noc.config import hash_mfa_pin
from rspm_voice_noc.domain.exceptions import (
    AuthenticationError,
    PolicyViolationError,
    TamperDetectedError,
)
from rspm_voice_noc.domain.models import (
    HitlApprovalToken,
    HitlTier,
    SignedReleaseResult,
    StagedProfileDiff,
)
from rspm_voice_noc.ports.interfaces import (
    AuditLogPort,
    CryptoVaultPort,
    SmdpProvisioningPort,
    TcaTemplatePort,
)


class HitlPolicyEngine:
    """Enforces GSMA SAS-SM separation of duties across Tier 1, Tier 2, and Tier 3 actions."""

    def __init__(
        self,
        expected_pin_hash: str,
        token_ttl_seconds: int = 120,
        max_tokens: int = 2000,
    ) -> None:
        self._expected_pin_hash = expected_pin_hash
        self._salt = expected_pin_hash.split("$", 1)[0]
        self._ttl_seconds = token_ttl_seconds
        self._max_tokens = max(20, max_tokens)
        self._lock = threading.Lock()
        self._tokens: OrderedDict[str, HitlApprovalToken] = OrderedDict()
        self._consumed_tokens: OrderedDict[str, None] = OrderedDict()

    def _prune_expired_locked(self, now: datetime) -> None:
        """Evict expired tokens and cap replay-tracking structures to prevent RAM growth."""
        expired_ids = [tid for tid, tok in self._tokens.items() if now > tok.expires_at_utc]
        for tid in expired_ids:
            self._tokens.pop(tid, None)
        while len(self._tokens) > self._max_tokens:
            self._tokens.popitem(last=False)
        while len(self._consumed_tokens) > self._max_tokens:
            self._consumed_tokens.popitem(last=False)

    def verify_mfa_pin(self, pin: str) -> bool:
        """Constant-time verification of L2 operator MFA PIN."""
        candidate = hash_mfa_pin(pin, salt=self._salt)
        return hmac.compare_digest(candidate, self._expected_pin_hash)

    def approve_staging(
        self,
        diff: StagedProfileDiff,
        mfa_pin: str,
        approver_id: str,
        audit_port: AuditLogPort,
        correlation_id: str,
    ) -> HitlApprovalToken:
        """Verify out-of-band MFA PIN and mint a single-use token bound to diff_sha256."""
        if not self.verify_mfa_pin(mfa_pin):
            audit_port.append(
                correlation_id=correlation_id,
                actor=approver_id,
                tier=HitlTier.TIER3_HARD_MFA_SIGN,
                action="mfa_approve_staging",
                outcome="DENIED_INVALID_PIN",
                details={"staging_id": diff.staging_id},
            )
            raise AuthenticationError("Invalid L2 MFA PIN")

        now = datetime.now(UTC)
        token = HitlApprovalToken(
            token_id=f"mfa_{secrets.token_urlsafe(16)}",
            staging_id=diff.staging_id,
            diff_sha256=diff.diff_sha256,
            approver_id=approver_id,
            issued_at_utc=now,
            expires_at_utc=now + timedelta(seconds=self._ttl_seconds),
        )
        with self._lock:
            self._prune_expired_locked(now)
            self._tokens[token.token_id] = token
            self._tokens.move_to_end(token.token_id)

        audit_port.append(
            correlation_id=correlation_id,
            actor=approver_id,
            tier=HitlTier.TIER3_HARD_MFA_SIGN,
            action="mfa_approve_staging",
            outcome="TOKEN_ISSUED",
            details={
                "staging_id": diff.staging_id,
                "diff_sha256": diff.diff_sha256,
                "expires_at_utc": token.expires_at_utc.isoformat(),
            },
        )
        return token

    def authorize_and_release(
        self,
        staging_id: str,
        token_id: str | None,
        tca_port: TcaTemplatePort,
        crypto_port: CryptoVaultPort,
        smdp_port: SmdpProvisioningPort,
        audit_port: AuditLogPort,
        correlation_id: str,
        actor: str = "voice_agent",
    ) -> SignedReleaseResult:
        """Execute Tier-3 signing & ES2+ release only with a valid, unconsumed, matching token."""
        if not token_id:
            audit_port.append(
                correlation_id=correlation_id,
                actor=actor,
                tier=HitlTier.TIER3_HARD_MFA_SIGN,
                action="sign_and_release_profile",
                outcome="BLOCKED_MISSING_MFA_TOKEN",
                details={"staging_id": staging_id},
            )
            raise PolicyViolationError(
                "Tier-3 Cryptographic Gate: voice execution blocked without L2 MFA token."
            )

        diff = tca_port.get_staged_diff(staging_id)

        with self._lock:
            if token_id in self._consumed_tokens:
                audit_port.append(
                    correlation_id=correlation_id,
                    actor=actor,
                    tier=HitlTier.TIER3_HARD_MFA_SIGN,
                    action="sign_and_release_profile",
                    outcome="BLOCKED_TOKEN_REPLAY",
                    details={"staging_id": staging_id, "token_id": token_id},
                )
                raise PolicyViolationError("MFA approval token has already been consumed.")

            token = self._tokens.get(token_id)
            if token is None:
                audit_port.append(
                    correlation_id=correlation_id,
                    actor=actor,
                    tier=HitlTier.TIER3_HARD_MFA_SIGN,
                    action="sign_and_release_profile",
                    outcome="BLOCKED_UNKNOWN_TOKEN",
                    details={"staging_id": staging_id},
                )
                raise PolicyViolationError("Unknown or invalid MFA approval token.")

            if datetime.now(UTC) > token.expires_at_utc:
                self._tokens.pop(token_id, None)
                audit_port.append(
                    correlation_id=correlation_id,
                    actor=actor,
                    tier=HitlTier.TIER3_HARD_MFA_SIGN,
                    action="sign_and_release_profile",
                    outcome="BLOCKED_TOKEN_EXPIRED",
                    details={"staging_id": staging_id},
                )
                raise PolicyViolationError("MFA approval token has expired.")

            self._prune_expired_locked(datetime.now(UTC))

            if token.staging_id != diff.staging_id:
                raise PolicyViolationError("MFA token staging_id mismatch.")

            if not hmac.compare_digest(token.diff_sha256, diff.diff_sha256):
                audit_port.append(
                    correlation_id=correlation_id,
                    actor=actor,
                    tier=HitlTier.TIER3_HARD_MFA_SIGN,
                    action="sign_and_release_profile",
                    outcome="TAMPER_DETECTED",
                    details={
                        "staging_id": staging_id,
                        "expected_hash": token.diff_sha256,
                        "actual_hash": diff.diff_sha256,
                    },
                )
                raise TamperDetectedError(
                    "Staged TCA payload digest changed after MFA approval; signing aborted."
                )

            self._consumed_tokens[token_id] = None
            self._consumed_tokens.move_to_end(token_id)
            while len(self._consumed_tokens) > self._max_tokens:
                self._consumed_tokens.popitem(last=False)

        es2_order_id = smdp_port.release_profile_order(
            staging_id=diff.staging_id,
            target_template_id=diff.target_template_id,
        )
        result = crypto_port.sign_staged_payload(diff=diff, es2_order_id=es2_order_id)
        tca_port.mark_staged_released(diff.staging_id)

        audit_port.append(
            correlation_id=correlation_id,
            actor=token.approver_id,
            tier=HitlTier.TIER3_HARD_MFA_SIGN,
            action="sign_and_release_profile",
            outcome="RELEASED",
            details={
                "staging_id": diff.staging_id,
                "target_template_id": diff.target_template_id,
                "diff_sha256": diff.diff_sha256,
                "es2_release_order_id": result.es2_release_order_id,
                "signing_curve": result.signing_curve.value,
            },
        )
        return result
