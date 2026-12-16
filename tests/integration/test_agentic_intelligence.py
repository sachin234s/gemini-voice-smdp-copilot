"""Integration tests for autonomous investigation, dry-runs, scenarios & SQLite diff state."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.adapters.tca_engine import TcaTemplateEngine
from rspm_voice_noc.api.main import create_app
from rspm_voice_noc.domain.models import EccCurve
from rspm_voice_noc.voice.tools import AgentToolDispatcher


def test_tca_staged_diff_persists_across_sqlite_restarts(tmp_path: Path) -> None:
    db_file = tmp_path / "tca_state.sqlite"
    engine1 = TcaTemplateEngine(db_path=db_file)
    staged = engine1.stage_clone_diff(
        source_template_id="KA_5G_SA_V3",
        target_circle="Maharashtra",
        target_vendor="Vendor X",
        target_curve=EccCurve.BRAINPOOL_P256R1,
    )
    engine1.close()

    engine2 = TcaTemplateEngine(db_path=db_file)
    restored = engine2.get_staged_diff(staged.staging_id)
    assert restored.diff_sha256 == staged.diff_sha256
    assert restored.target_template_id == "MA_5G_IOT_VENDORX_V3"
    engine2.close()


def test_autonomous_investigation_compound_and_canary_scenarios(container: AppContainer) -> None:
    app = create_app(settings=container.settings, container=container)
    client = TestClient(app)

    # 1. Compound Curve (8.1.1) + Expiring Cert Investigation
    inv_res = client.post(
        "/api/agent/investigate",
        json={"goal": "Maharashtra activations dropped — find root cause and safe plan"},
    )
    assert inv_res.status_code == 200
    inv = inv_res.json()["investigation"]
    assert inv["scenario_detected"] == "compound_curve_cert"
    assert inv["recommended_action"] == "APPROVE_MFA_AND_ROTATE_CERT"
    assert len(inv["steps"]) == 4
    assert inv["staged_diff"]["target_template_id"] == "MA_5G_IOT_VENDORX_V3"
    assert any("vendor_x_euicc_signing_brainpool" in r for r in inv["compound_risks"])

    cands = {c["template_id"]: c for c in inv["candidates_evaluated"]}
    assert cands["DL_LEGACY_4G_V1"]["passed"] is False
    assert cands["MH_IOT_V2"]["passed"] is False
    assert cands["KA_5G_SA_V3"]["passed"] is True

    # 2. Switch to Canary NVM Regression (Error 8.2.4) -> must recommend rollback, NOT stage fix
    scn_res = client.post(
        "/api/smdp/scenario",
        json={"scenario": "canary_nvm_regression"},
    )
    assert scn_res.status_code == 200
    assert scn_res.json()["scenario"] == "canary_nvm_regression"

    inv2_res = client.post(
        "/api/agent/investigate",
        json={"goal": "Investigate Maharashtra post-patch drop"},
    )
    assert inv2_res.status_code == 200
    inv2 = inv2_res.json()["investigation"]
    assert inv2["scenario_detected"] == "canary_nvm_regression"
    assert inv2["recommended_action"] == "ROLLBACK_TO_MH_IOT_V2"
    assert inv2["staged_diff"] is None

    # 3. Unknown scenario validation -> 422, then reset back to compound_curve_cert
    bad_scn = client.post("/api/smdp/scenario", json={"scenario": "unknown_chaos"})
    assert bad_scn.status_code == 422

    # 4. Healthy circle check -> MONITOR_ONLY
    inv3_res = client.post(
        "/api/agent/investigate",
        json={"goal": "Check Karnataka activations"},
    )
    assert inv3_res.status_code == 200
    assert inv3_res.json()["investigation"]["recommended_action"] == "MONITOR_ONLY"

    reset_res = client.post("/api/smdp/scenario", json={"scenario": "compound_curve_cert"})
    assert reset_res.status_code == 200


def test_agent_dispatcher_dry_run_and_autonomous_tools(container: AppContainer) -> None:
    dispatcher = AgentToolDispatcher(container)

    dry_bad, _ = dispatcher.dispatch(
        "dry_run_tca_candidate",
        {
            "candidate_template_id": "DL_LEGACY_4G_V1",
            "target_vendor": "Vendor X",
            "target_curve": "brainpoolP256r1",
        },
        "corr_dry_1",
    )
    assert dry_bad["evaluation"]["passed"] is False

    inv_res, inv_trace = dispatcher.dispatch(
        "run_autonomous_investigation",
        {"goal": "Maharashtra drop investigate"},
        "corr_inv_1",
    )
    assert inv_res["investigation"]["staged_diff"]["target_template_id"] == "MA_5G_IOT_VENDORX_V3"
    assert "investigation" in inv_trace
