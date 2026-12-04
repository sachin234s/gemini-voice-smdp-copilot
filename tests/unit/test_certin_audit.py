"""Unit tests for CERT-In SHA-256 hash-chained audit logging."""

from __future__ import annotations

from rspm_voice_noc.domain.models import HitlTier
from rspm_voice_noc.security.certin_audit import CertInHashChainAuditLogger


def test_certin_hash_chain_and_tamper_detection() -> None:
    audit = CertInHashChainAuditLogger(":memory:")
    r1 = audit.append("c1", "engineer", HitlTier.TIER1_AUTO_READ, "query", "SUCCESS", {"n": 2})
    r2 = audit.append("c1", "engineer", HitlTier.TIER2_SPOKEN_READBACK_STAGE, "stage", "STAGED", {})

    assert r1.timestamp_ist.endswith("+05:30")
    assert r2.prev_hash == r1.entry_hash
    assert audit.verify_chain() is True

    # Mutate row 1 directly in SQLite -> chain verification must fail.
    audit._conn.execute("UPDATE certin_audit_log SET outcome = 'FORGED' WHERE seq = 1")
    audit._conn.commit()
    assert audit.verify_chain() is False
    audit.close()
