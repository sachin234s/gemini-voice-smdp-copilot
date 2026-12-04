"""Unit tests for TCA v3.3 template engine."""

from __future__ import annotations

import pytest

from rspm_voice_noc.adapters.tca_engine import TcaTemplateEngine
from rspm_voice_noc.domain.exceptions import NotFoundError
from rspm_voice_noc.domain.models import EccCurve, StagedStatus


def test_tca_clone_diff_and_release() -> None:
    engine = TcaTemplateEngine()
    templates = engine.list_templates()
    assert len(templates) >= 2

    staged = engine.stage_clone_diff(
        source_template_id="KA_5G_SA_V3",
        target_circle="Maharashtra",
        target_vendor="Vendor X",
        target_curve=EccCurve.BRAINPOOL_P256R1,
    )
    assert staged.previous_curve == EccCurve.NIST_P256
    assert staged.new_curve == EccCurve.BRAINPOOL_P256R1
    assert staged.status == StagedStatus.AWAITING_HITL_MFA
    assert len(staged.diff_sha256) == 64

    released = engine.mark_staged_released(staged.staging_id)
    assert released.status == StagedStatus.RELEASED
    new_tpl = engine.get_template(staged.target_template_id)
    assert new_tpl.ecc_curve == EccCurve.BRAINPOOL_P256R1


def test_tca_unknown_template_raises() -> None:
    engine = TcaTemplateEngine()
    with pytest.raises(NotFoundError):
        engine.get_template("DOES_NOT_EXIST")
