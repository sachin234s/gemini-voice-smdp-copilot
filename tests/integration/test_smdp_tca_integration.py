"""Integration Harness 1: Stateful SM-DP+ & TCA Sandbox Contract Integration."""

from __future__ import annotations

from pathlib import Path

from rspm_voice_noc.adapters.smdp_simulator import SimulatorSmdpAdapter
from rspm_voice_noc.adapters.tca_engine import TcaTemplateEngine
from rspm_voice_noc.domain.models import EccCurve, StagedStatus


def test_smdp_simulator_and_tca_contract_flow(tmp_path: Path) -> None:
    smdp = SimulatorSmdpAdapter(tmp_path / "smdp.sqlite")
    tca = TcaTemplateEngine()

    mh_failures = smdp.query_logs(circle="Maharashtra", vendor="Vendor X", status="FAILED")
    assert len(mh_failures) >= 2
    assert any("brainpoolP256r1" in log.error_detail for log in mh_failures)

    ka_healthy = smdp.query_logs(circle="Karnataka", status="SUCCESS")
    assert len(ka_healthy) == 1

    staged = tca.stage_clone_diff(
        source_template_id="KA_5G_SA_V3",
        target_circle="Maharashtra",
        target_vendor="Vendor X",
        target_curve=EccCurve.BRAINPOOL_P256R1,
    )
    order_id = smdp.release_profile_order(staged.staging_id, staged.target_template_id)
    assert order_id.startswith("ES2_REL_")

    released = tca.mark_staged_released(staged.staging_id)
    assert released.status == StagedStatus.RELEASED
    smdp.close()
