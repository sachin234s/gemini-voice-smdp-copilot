"""Real ECDSA (NIST P-256 & BrainpoolP256r1) cryptographic vault simulator."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

from rspm_voice_noc.domain.models import (
    EccCurve,
    HsmCertificateStatus,
    SignedReleaseResult,
    StagedProfileDiff,
)


class LocalCryptoVaultAdapter:
    """Provides real ECDSA signing over NIST P-256 and BrainpoolP256r1 plus cert checks."""

    def __init__(self) -> None:
        self._keys: dict[EccCurve, ec.EllipticCurvePrivateKey] = {
            EccCurve.NIST_P256: ec.generate_private_key(ec.SECP256R1()),
            EccCurve.BRAINPOOL_P256R1: ec.generate_private_key(ec.BrainpoolP256R1()),
        }

    def check_certificates(self, vendor: str | None = None) -> list[HsmCertificateStatus]:
        """Return simulated HSM (PKCS#11) & PKCS#12 cert statuses with expiry alerts."""
        now = datetime.now(UTC)
        certs = [
            HsmCertificateStatus(
                cert_alias="smdp_ci_root_nist_p256",
                keystore_type="HSM (PKCS#11)",
                ecc_curve=EccCurve.NIST_P256,
                issuer="GSMA CI India Root CA",
                expires_at_utc=now + timedelta(days=240),
                days_remaining=240,
                mtls_compliant=True,
                warning=None,
            ),
            HsmCertificateStatus(
                cert_alias="vendor_x_euicc_signing_brainpool",
                keystore_type="PKCS#12 / Cloud KMS Bridge",
                ecc_curve=EccCurve.BRAINPOOL_P256R1,
                issuer="GSMA CI Vendor X SubCA",
                expires_at_utc=now + timedelta(hours=48),
                days_remaining=2,
                mtls_compliant=True,
                warning="Rotation due within 48 hours; schedule PKCS#12 renewal.",
            ),
        ]
        if vendor:
            v_low = vendor.lower().strip()
            filtered = [c for c in certs if v_low in c.cert_alias or v_low in c.issuer.lower()]
            return filtered or certs
        return certs

    def sign_staged_payload(
        self,
        diff: StagedProfileDiff,
        es2_order_id: str,
    ) -> SignedReleaseResult:
        """Sign the staged diff SHA-256 using the requested ECC curve."""
        private_key = self._keys[diff.new_curve]
        signature = private_key.sign(
            diff.diff_sha256.encode("utf-8"),
            ec.ECDSA(hashes.SHA256()),
        )
        return SignedReleaseResult(
            staging_id=diff.staging_id,
            target_template_id=diff.target_template_id,
            diff_sha256=diff.diff_sha256,
            signature_hex=signature.hex(),
            signing_curve=diff.new_curve,
            keystore_used=f"HSM-PKCS11/{diff.new_curve.value}",
            es2_release_order_id=es2_order_id,
            released_at_utc=datetime.now(UTC),
        )

    def verify_signature(
        self,
        curve: EccCurve,
        diff_sha256: str,
        signature_hex: str,
    ) -> bool:
        """Verify an ECDSA signature produced by sign_staged_payload."""
        public_key = self._keys[curve].public_key()
        try:
            public_key.verify(
                bytes.fromhex(signature_hex),
                diff_sha256.encode("utf-8"),
                ec.ECDSA(hashes.SHA256()),
            )
            return True
        except Exception:
            return False
