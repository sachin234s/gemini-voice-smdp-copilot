"""Integration Harness 2: Cryptographic Vault & 3-Tier HITL Gate over HTTP API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.main import create_app
from rspm_voice_noc.domain.models import EccCurve


def test_http_hitl_gate_fail_closed_and_ecdsa_verification(container: AppContainer) -> None:
    app = create_app(settings=container.settings, container=container)
    client = TestClient(app)

    # Tier 2: Stage Brainpool patch via HTTP
    stg_res = client.post(
        "/api/staged",
        json={
            "source_template_id": "KA_5G_SA_V3",
            "target_circle": "Maharashtra",
            "target_vendor": "Vendor X",
            "target_curve": EccCurve.BRAINPOOL_P256R1.value,
        },
    )
    assert stg_res.status_code == 200
    staged = stg_res.json()["staged_diff"]
    staging_id = staged["staging_id"]

    # Tier 3 without token -> 403
    no_tok = client.post("/api/hitl/release", json={"staging_id": staging_id})
    assert no_tok.status_code == 403

    # Tier 3 wrong PIN -> 403
    bad_pin = client.post(
        "/api/hitl/approve",
        json={"staging_id": staging_id, "mfa_pin": "999999", "execute_immediately": True},
    )
    assert bad_pin.status_code == 403

    # Tier 3 valid PIN -> ECDSA BrainpoolP256r1 signature verified
    ok = client.post(
        "/api/hitl/approve",
        json={"staging_id": staging_id, "mfa_pin": "258096", "execute_immediately": True},
    )
    assert ok.status_code == 200
    rel = ok.json()["release"]
    assert container.crypto.verify_signature(
        curve=EccCurve.BRAINPOOL_P256R1,
        diff_sha256=rel["diff_sha256"],
        signature_hex=rel["signature_hex"],
    )

    # Audit chain remains intact across blocked + approved events
    audit_res = client.get("/api/audit")
    assert audit_res.status_code == 200
    assert audit_res.json()["chain_valid"] is True
