"""Unit tests for deterministic Indian telecom PII & key redaction."""

from __future__ import annotations

from rspm_voice_noc.security.redactor import RedactionGateway


def test_scrub_indian_pii_and_sim_keys() -> None:
    gw = RedactionGateway("unit-test-secret")
    raw = (
        "Failed for IMSI=404451234567890 MSISDN +919820112233 "
        "ICCID 899100012345678901 EID 89049032001001234500000000000001 "
        "Ki=00112233445566778899aabbccddeeff opc:ffeeddccbbaa99887766554433221100 "
        "Bearer=supersecrettoken123"
    )
    scrubbed = gw.scrub_text(raw)

    for sensitive in (
        "404451234567890",
        "+919820112233",
        "9820112233",
        "899100012345678901",
        "89049032001001234500000000000001",
        "00112233445566778899aabbccddeeff",
        "ffeeddccbbaa99887766554433221100",
        "supersecrettoken123",
    ):
        assert sensitive not in scrubbed

    assert "IMSI_TOK_" in scrubbed
    assert "MSISDN_TOK_" in scrubbed
    assert "ICCID_TOK_" in scrubbed
    assert "EID_TOK_" in scrubbed
    assert "[REDACTED_SECRET]" in scrubbed


def test_tokenization_is_deterministic_for_correlation() -> None:
    gw = RedactionGateway("unit-test-secret")
    a = gw.scrub_text("Subscriber 404451234567890")
    b = gw.scrub_text("Retry 404451234567890")
    assert a.split()[-1] == b.split()[-1]


def test_recursive_scrub_value() -> None:
    gw = RedactionGateway("unit-test-secret")
    payload = {"nested": [{"msisdn": "+919845098765", "ok": 42}]}
    res = gw.scrub_value(payload)
    assert "9845098765" not in str(res)
    assert res["nested"][0]["ok"] == 42
