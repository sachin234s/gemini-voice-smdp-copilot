"""Unit tests for 3-Tier HITL policy engine and diff-hash MFA binding."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.domain.exceptions import (
    AuthenticationError,
    PolicyViolationError,
    TamperDetectedError,
)
from rspm_voice_noc.domain.models import EccCurve


def test_voice_blocked_without_mfa_token(container: AppContainer) -> None:
    staged = container.tca.stage_clone_diff(
        source_template_id="KA_5G_SA_V3",
        target_circle="Maharashtra",
        target_vendor="Vendor X",
        target_curve=EccCurve.BRAINPOOL_P256R1,
    )
    with pytest.raises(PolicyViolationError, match="voice execution blocked"):
        container.hitl.authorize_and_release(
            staging_id=staged.staging_id,
            token_id=None,
            tca_port=container.tca,
            crypto_port=container.crypto,
            smdp_port=container.smdp,
            audit_port=container.audit,
            correlation_id="corr_1",
        )


def test_wrong_pin_denied(container: AppContainer) -> None:
    staged = container.tca.stage_clone_diff(
        "KA_5G_SA_V3", "Maharashtra", "Vendor X", EccCurve.BRAINPOOL_P256R1
    )
    with pytest.raises(AuthenticationError):
        container.hitl.approve_staging(
            diff=staged,
            mfa_pin="000000",
            approver_id="sachin",
            audit_port=container.audit,
            correlation_id="corr_2",
        )


def test_token_single_use_and_expiry(container: AppContainer) -> None:
    staged = container.tca.stage_clone_diff(
        "KA_5G_SA_V3", "Maharashtra", "Vendor X", EccCurve.BRAINPOOL_P256R1
    )
    token = container.hitl.approve_staging(
        diff=staged,
        mfa_pin="258096",
        approver_id="sachin",
        audit_port=container.audit,
        correlation_id="corr_3",
    )
    res = container.hitl.authorize_and_release(
        staging_id=staged.staging_id,
        token_id=token.token_id,
        tca_port=container.tca,
        crypto_port=container.crypto,
        smdp_port=container.smdp,
        audit_port=container.audit,
        correlation_id="corr_3",
    )
    assert res.es2_release_order_id.startswith("ES2_REL_")

    # Replay attempt must fail closed.
    with pytest.raises(PolicyViolationError, match="already been consumed"):
        container.hitl.authorize_and_release(
            staging_id=staged.staging_id,
            token_id=token.token_id,
            tca_port=container.tca,
            crypto_port=container.crypto,
            smdp_port=container.smdp,
            audit_port=container.audit,
            correlation_id="corr_3",
        )

    # Expired token must fail closed.
    staged2 = container.tca.stage_clone_diff(
        "KA_5G_SA_V3", "Maharashtra", "Vendor X", EccCurve.BRAINPOOL_P256R1
    )
    tok2 = container.hitl.approve_staging(
        diff=staged2,
        mfa_pin="258096",
        approver_id="sachin",
        audit_port=container.audit,
        correlation_id="corr_4",
    )
    expired = tok2.model_copy(update={"expires_at_utc": datetime.now(UTC) - timedelta(seconds=1)})
    container.hitl._tokens[tok2.token_id] = expired
    with pytest.raises(PolicyViolationError, match="expired"):
        container.hitl.authorize_and_release(
            staging_id=staged2.staging_id,
            token_id=tok2.token_id,
            tca_port=container.tca,
            crypto_port=container.crypto,
            smdp_port=container.smdp,
            audit_port=container.audit,
            correlation_id="corr_4",
        )


def test_tamper_detection_on_mutated_diff(container: AppContainer) -> None:
    staged = container.tca.stage_clone_diff(
        "KA_5G_SA_V3", "Maharashtra", "Vendor X", EccCurve.BRAINPOOL_P256R1
    )
    token = container.hitl.approve_staging(
        diff=staged,
        mfa_pin="258096",
        approver_id="sachin",
        audit_port=container.audit,
        correlation_id="corr_5",
    )
    mutated = staged.model_copy(update={"diff_sha256": "f" * 64})
    container.tca.replace_staged_diff_for_test(mutated)

    with pytest.raises(TamperDetectedError):
        container.hitl.authorize_and_release(
            staging_id=staged.staging_id,
            token_id=token.token_id,
            tca_port=container.tca,
            crypto_port=container.crypto,
            smdp_port=container.smdp,
            audit_port=container.audit,
            correlation_id="corr_5",
        )
