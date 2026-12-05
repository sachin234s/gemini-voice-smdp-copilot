"""End-to-End Test: Full 4-Turn Noisy Bengaluru NOC Scenario -> Tier-3 MFA -> CERT-In Audit."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.main import create_app
from rspm_voice_noc.domain.models import EccCurve, StagedStatus
from tests.conftest import FakeLiveVoiceSession, fake_session_cm


def test_full_4_turn_noisy_noc_workflow_e2e(container: AppContainer) -> None:
    fake = FakeLiveVoiceSession(
        scripted_events=[
            # Turn 1: Hinglish/Kanglish query on Maharashtra failures
            {"type": "input_transcript", "text": "Maharashtra SGP.32 profiles fail yak aagtide?"},
            {
                "type": "tool_call",
                "calls": [
                    {
                        "id": "tc_1",
                        "name": "query_es9_logs",
                        "args": {"circle": "Maharashtra", "status": "FAILED"},
                    },
                    {"id": "tc_2", "name": "check_hsm_cert", "args": {"vendor": "Vendor X"}},
                ],
            },
            # Turn 2: Mid-sentence barge-in & clone Karnataka template with Brainpool
            {"type": "barge_in"},
            {
                "type": "input_transcript",
                "text": "Ruko, sirf Vendor X dikhao aur Karnataka template clone karo.",
            },
            {
                "type": "tool_call",
                "calls": [
                    {
                        "id": "tc_3",
                        "name": "stage_profile_diff",
                        "args": {
                            "source_template_id": "KA_5G_SA_V3",
                            "target_circle": "Maharashtra",
                            "target_vendor": "Vendor X",
                            "target_curve": EccCurve.BRAINPOOL_P256R1.value,
                        },
                    }
                ],
            },
            {
                "type": "output_transcript",
                "text": "Staged MA_5G_IOT_VENDORX_V3 with brainpoolP256r1. Confirm via L2 MFA PIN.",
            },
            None,
        ]
    )

    app = create_app(
        settings=container.settings,
        container=container,
        live_session_factory=lambda: fake_session_cm(fake),
    )
    client = TestClient(app)

    # Verify static UI loads
    ui_res = client.get("/")
    assert ui_res.status_code == 200
    assert "RSPM Telecom NOC Workbench" in ui_res.text

    ws_events: list[dict[str, Any]] = []
    with client.websocket_connect("/ws/voice") as ws:
        ws.send_json({"type": "text", "text": "Start noisy NOC triage"})
        while True:
            try:
                ws_events.append(ws.receive_json())
            except Exception:
                break

    staged_events = [e for e in ws_events if e.get("type") == "tool_trace" and e.get("staged_diff")]
    assert len(staged_events) == 1
    staged_diff = staged_events[0]["staged_diff"]
    staging_id = staged_diff["staging_id"]
    assert staged_diff["status"] == StagedStatus.AWAITING_HITL_MFA.value
    assert staged_diff["new_curve"] == EccCurve.BRAINPOOL_P256R1.value

    # Voice-only attempt to sign & release without MFA token must fail closed (403)
    blocked = client.post("/api/hitl/release", json={"staging_id": staging_id})
    assert blocked.status_code == 403

    # Out-of-band Tier-3 L2 MFA PIN approval unlocks ECDSA signing & ES2+ release
    approved = client.post(
        "/api/hitl/approve",
        json={"staging_id": staging_id, "mfa_pin": "258096", "execute_immediately": True},
    )
    assert approved.status_code == 200
    release = approved.json()["release"]
    assert release["signing_curve"] == EccCurve.BRAINPOOL_P256R1.value
    assert release["es2_release_order_id"].startswith("ES2_REL_")

    # Verify staged state is RELEASED and CERT-In audit chain is unbroken
    final_staged = client.get(f"/api/staged/{staging_id}").json()["staged_diff"]
    assert final_staged["status"] == StagedStatus.RELEASED.value
    assert len(client.get("/api/staged").json()["staged_diffs"]) >= 1

    # Post-patch ES9+ verification download must succeed with BrainpoolP256r1
    verify_res = client.post(
        "/api/smdp/verify-download",
        json={"template_id": final_staged["target_template_id"]},
    )
    assert verify_res.status_code == 200
    assert verify_res.json()["log"]["status"] == "SUCCESS"

    # Rotate expiring Vendor X certificate and confirm warning clears
    rot_res = client.post("/api/certs/vendor_x_euicc_signing_brainpool/rotate")
    assert rot_res.status_code == 200
    assert rot_res.json()["certificate"]["days_remaining"] == 180
    assert rot_res.json()["certificate"]["warning"] is None

    audit_data = client.get("/api/audit").json()
    assert audit_data["chain_valid"] is True
    actions = [r["action"] for r in audit_data["records"]]
    assert "query_es9_logs" in actions
    assert "stage_profile_diff" in actions
    assert "sign_and_release_profile" in actions
    assert "verify_es9_download" in actions
    assert "rotate_certificate" in actions
