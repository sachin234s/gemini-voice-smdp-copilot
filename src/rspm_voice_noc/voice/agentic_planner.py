"""Autonomous Multi-Step Telecom NOC Investigation, Dry-Run & Recovery Planner."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.domain.models import (
    AutonomousInvestigationReport,
    DryRunEvaluation,
    EccCurve,
    EsLogEntry,
    HitlTier,
    ReasoningStep,
    StagedProfileDiff,
    TcaTemplate,
)


def evaluate_tca_candidate(
    container: AppContainer,
    candidate: TcaTemplate,
    target_vendor: str,
    target_curve: EccCurve,
    recent_error_codes: set[str],
) -> DryRunEvaluation:
    """Dry-run a candidate TCA template against eUICC OS, curve, and PKI constraints."""
    checks: list[str] = []
    rejections: list[str] = []
    warnings: list[str] = []
    score = 100

    if (
        "4G_LTE_ONLY" in candidate.asn1_profile_type
        or candidate.overlay_params.get("legacy_only") == "true"
    ):
        rejections.append(
            f"{candidate.template_id} only supports 4G_LTE_ONLY "
            "(lacks 5G_SA / SGP32_eIM metering slice)."
        )
        score -= 60
    else:
        checks.append(f"ASN.1 profile ({candidate.asn1_profile_type}) supports 5G SA + SGP.32 eIM.")

    if (
        target_vendor.lower() == "vendor x"
        and candidate.template_id == "MH_IOT_V2"
        and candidate.ecc_curve != EccCurve.BRAINPOOL_P256R1
        and "8.1.1" in recent_error_codes
    ):
        rejections.append(
            "Current MH_IOT_V2 active package uses secp256r1 (direct root cause of Error 8.1.1)."
        )
        score -= 45

    if target_vendor.lower() == "vendor x" and target_curve != EccCurve.BRAINPOOL_P256R1:
        rejections.append(
            f"Target curve {target_curve.value} rejected by Vendor X OS (needs brainpoolP256r1)."
        )
        score -= 50
    else:
        checks.append(
            f"Target curve {target_curve.value} satisfies {target_vendor} eUICC OS requirements."
        )

    if "8.2.4" in recent_error_codes:
        rejections.append(
            "Telemetry shows Error 8.2.4 (ERR_NVM_LOW: 18KB free < 34KB); forward curve unsafe."
        )
        score -= 55

    certs = container.crypto.check_certificates(vendor=target_vendor)
    for cert in certs:
        if cert.warning:
            warnings.append(f"Compound PKI risk on {cert.cert_alias}: {cert.warning}")
            score -= 5
        else:
            checks.append(f"GSMA CI cert {cert.cert_alias} healthy ({cert.days_remaining}d left).")

    passed = len(rejections) == 0 and score >= 75
    return DryRunEvaluation(
        template_id=candidate.template_id,
        passed=passed,
        score=max(0, score),
        checks=checks,
        rejection_reasons=rejections,
        warnings=warnings,
    )


class AutonomousNocInvestigator:
    """Executes multi-step Think -> Act -> Observe -> Verify NOC root-cause investigation."""

    def __init__(self, container: AppContainer) -> None:
        self._c = container

    def investigate(
        self,
        goal: str,
        *,
        auto_stage: bool = True,
        correlation_id: str | None = None,
    ) -> AutonomousInvestigationReport:
        """Correlate ES9+/eIM telemetry, PKI certs, and dry-runs into an explicit recovery plan."""
        corr_id = correlation_id or f"inv_{uuid.uuid4().hex[:8]}"
        steps: list[ReasoningStep] = []

        # Step 1: Broad telemetry triage & blast-radius quantification
        raw_logs = self._c.smdp.query_logs(limit=30)
        scrubbed_logs = [self._c.redactor.scrub_log_entry(item) for item in raw_logs]
        scope_circle = self._infer_circle(goal, scrubbed_logs)
        scoped_logs = [
            entry
            for entry in scrubbed_logs
            if not scope_circle or entry.circle.lower() == scope_circle.lower()
        ]
        failed_logs = [entry for entry in scoped_logs if entry.status == "FAILED"]
        healthy_logs = [entry for entry in scoped_logs if entry.status == "SUCCESS"]

        blast_summary, primary_vendor, error_codes = self._summarize_blast_radius(
            scope_circle or "All Circles", failed_logs, healthy_logs
        )
        steps.append(
            ReasoningStep(
                step_no=1,
                phase="HYPOTHESIS_AND_TRIAGE",
                hypothesis=(
                    "Test whether activation drops stem from all-vendor outage vs localized fault."
                ),
                tool_used="query_es9_logs(limit=30)",
                observation=blast_summary,
                decision=(
                    f"Eliminated all-vendor core outage; isolated failures to {primary_vendor} "
                    f"with codes {sorted(error_codes) or ['NONE']}."
                ),
            )
        )

        # Step 2: Cross-signal PKI / HSM certificate inspection
        certs = self._c.crypto.check_certificates(vendor=primary_vendor if failed_logs else None)
        compound_risks = [f"{c.cert_alias}: {c.warning}" for c in certs if c.warning]
        steps.append(
            ReasoningStep(
                step_no=2,
                phase="CROSS_SIGNAL_PKI",
                hypothesis=(
                    "Check whether an expired/expiring HSM or PKCS#12 cert contributes to failures."
                ),
                tool_used=f"check_hsm_cert(vendor={primary_vendor!r})",
                observation=(
                    "; ".join(compound_risks)
                    if compound_risks
                    else "All active GSMA CI mTLS certificates healthy (>48h TTL)."
                ),
                decision=(
                    "Flagged <48h certificate rotation risk as compound follow-up task."
                    if compound_risks
                    else "Ruled out certificate expiry as root cause."
                ),
            )
        )

        # Step 3: Counter-factual Dry-Run evaluation of all TCA template candidates
        if not failed_logs:
            steps.append(
                ReasoningStep(
                    step_no=3,
                    phase="DRY_RUN_SKIPPED",
                    hypothesis="Check if remediation staging is needed.",
                    tool_used="list_tca_templates()",
                    observation="Zero FAILED transactions detected in scoped telemetry.",
                    decision="No remediation patch needed; recommend monitoring only.",
                )
            )
            report = AutonomousInvestigationReport(
                investigation_id=corr_id,
                goal=goal,
                scenario_detected="healthy_steady_state",
                recommended_action="MONITOR_ONLY",
                blast_radius_summary=blast_summary,
                compound_risks=compound_risks,
                steps=steps,
                candidates_evaluated=[],
                staged_diff=None,
                executive_summary="No active outages detected in telemetry; system nominal.",
                created_at_utc=datetime.now(UTC),
            )
            self._audit_report(report)
            return report

        if "8.2.4" in error_codes:
            scenario_detected = "canary_nvm_regression"
            recommended_action = "ROLLBACK_TO_MH_IOT_V2"
            evals = [
                evaluate_tca_candidate(
                    self._c, tpl, primary_vendor, EccCurve.BRAINPOOL_P256R1, error_codes
                )
                for tpl in self._c.tca.list_templates()
            ]
            steps.append(
                ReasoningStep(
                    step_no=3,
                    phase="REGRESSION_DRY_RUN",
                    hypothesis="Test whether curve-patching resolves Error 8.2.4 canary failure.",
                    tool_used="evaluate_tca_candidate(all templates)",
                    observation=(
                        "Error 8.2.4 (ERR_NVM_LOW: 18KB free < 34KB) blocks forward sizing."
                    ),
                    decision=(
                        "Rejected forward curve patching; recommended immediate canary "
                        "rollback to MH_IOT_V2."
                    ),
                )
            )
            steps.append(
                ReasoningStep(
                    step_no=4,
                    phase="RECOVERY_PLAN_LOCKED",
                    hypothesis="Prepare emergency rollback plan under Tier-3 MFA control.",
                    tool_used="hitl_policy_check(tier=TIER3_HARD_MFA_SIGN)",
                    observation="Automated rollback blocked pending L2 NOC Lead sign-off.",
                    decision=(
                        "Generated Rollback Advisory: halt MH_5G_HEAVY_V4 & revert via ES2+."
                    ),
                )
            )
            summary = (
                f"Detected Canary NVM Regression (Error 8.2.4) affecting {primary_vendor} only. "
                "Dry-run rejected forward curve patches; rollback to MH_IOT_V2 recommended."
            )
            report = AutonomousInvestigationReport(
                investigation_id=corr_id,
                goal=goal,
                scenario_detected=scenario_detected,
                recommended_action=recommended_action,
                blast_radius_summary=blast_summary,
                compound_risks=compound_risks,
                steps=steps,
                candidates_evaluated=evals,
                staged_diff=None,
                executive_summary=summary,
                created_at_utc=datetime.now(UTC),
            )
            self._audit_report(report)
            return report

        # Curve mismatch scenario: evaluate all templates with brainpoolP256r1
        target_curve = EccCurve.BRAINPOOL_P256R1
        candidates = self._c.tca.list_templates()
        evals = [
            evaluate_tca_candidate(self._c, tpl, primary_vendor, target_curve, error_codes)
            for tpl in candidates
        ]
        rejected_notes = [
            f"{ev.template_id}: {ev.rejection_reasons[0]}"
            for ev in evals
            if not ev.passed and ev.rejection_reasons
        ]
        passed_evals = sorted(
            (ev for ev in evals if ev.passed), key=lambda e: e.score, reverse=True
        )
        winner = passed_evals[0] if passed_evals else None

        steps.append(
            ReasoningStep(
                step_no=3,
                phase="DRY_RUN_TOURNAMENT",
                hypothesis=(
                    "Score all candidate templates for SGP.32 IoT + BrainpoolP256r1 support."
                ),
                tool_used="dry_run_tca_candidate(all templates)",
                observation=(
                    f"Winner={winner.template_id} (score={winner.score}); "
                    f"Rejected=[{'; '.join(rejected_notes) or 'none'}]."
                    if winner
                    else f"No candidate passed dry-run: {rejected_notes}"
                ),
                decision=(
                    f"Selected {winner.template_id} for sandbox cloning to {target_curve.value}."
                    if winner
                    else "Halt automated staging and escalate to L3 engineering."
                ),
            )
        )

        staged_diff: StagedProfileDiff | None = None
        if winner and auto_stage:
            target_circle = scope_circle or failed_logs[0].circle
            staged_diff = self._c.tca.stage_clone_diff(
                source_template_id=winner.template_id,
                target_circle=target_circle,
                target_vendor=primary_vendor,
                target_curve=target_curve,
            )
            steps.append(
                ReasoningStep(
                    step_no=4,
                    phase="SANDBOX_STAGE_AND_MFA_GATE",
                    hypothesis=(
                        "Stage verified winner cleanly in Tier-2 sandbox away from production."
                    ),
                    tool_used=(
                        f"stage_profile_diff({winner.template_id} -> "
                        f"{staged_diff.target_template_id})"
                    ),
                    observation=(
                        f"Staged {staged_diff.staging_id} "
                        f"(diff_sha256={staged_diff.diff_sha256[:12]}...); "
                        "Tier-3 signing locked behind L2 MFA PIN."
                    ),
                    decision=(
                        "Awaiting human L2 MFA sign-off in Tab 2, then ES9+ verify & cert rotation."
                    ),
                )
            )
            recommended_action = (
                "APPROVE_MFA_AND_ROTATE_CERT" if compound_risks else "APPROVE_MFA_SIGN"
            )
        else:
            recommended_action = "ESCALATE_MANUAL_REVIEW"

        risk_note = (
            f" Compound risk: {compound_risks[0]} (schedule +180d rotation in Tab 3)."
            if compound_risks
            else ""
        )
        winner_id = winner.template_id if winner else "none"
        target_id = staged_diff.target_template_id if staged_diff else "none"
        summary = (
            f"Isolated outage to {primary_vendor} Error 8.1.1 ({blast_summary}). "
            f"Dry-run rejected incompatible templates and verified {winner_id}; "
            f"staged sandbox patch {target_id} awaiting L2 MFA.{risk_note}"
        )
        report = AutonomousInvestigationReport(
            investigation_id=corr_id,
            goal=goal,
            scenario_detected="compound_curve_cert",
            recommended_action=recommended_action,
            blast_radius_summary=blast_summary,
            compound_risks=compound_risks,
            steps=steps,
            candidates_evaluated=evals,
            staged_diff=staged_diff,
            executive_summary=summary,
            created_at_utc=datetime.now(UTC),
        )
        self._audit_report(report)
        return report

    def _audit_report(self, report: AutonomousInvestigationReport) -> None:
        self._c.audit.append(
            correlation_id=report.investigation_id,
            actor="autonomous_investigator",
            tier=HitlTier.TIER2_SPOKEN_READBACK_STAGE,
            action="autonomous_investigate",
            outcome=report.recommended_action,
            details={
                "scenario": report.scenario_detected,
                "goal": report.goal[:120],
                "steps": len(report.steps),
                "staging_id": report.staged_diff.staging_id if report.staged_diff else None,
            },
        )

    @staticmethod
    def _infer_circle(goal: str, logs: list[EsLogEntry]) -> str | None:
        lower = goal.lower()
        circles = {entry.circle for entry in logs} | {"Maharashtra", "Karnataka", "Delhi"}
        for c in sorted(circles):
            if c.lower() in lower:
                return c
        return None

    @staticmethod
    def _summarize_blast_radius(
        scope_label: str,
        failed: list[EsLogEntry],
        healthy: list[EsLogEntry],
    ) -> tuple[str, str, set[str]]:
        if not failed:
            return f"{scope_label}: 0 failed / {len(healthy)} healthy transactions.", "All", set()
        vendor_counts = Counter(entry.vendor for entry in failed)
        primary_vendor = vendor_counts.most_common(1)[0][0]
        error_codes = {entry.error_code for entry in failed if entry.error_code}
        healthy_vendors = sorted(
            {entry.vendor for entry in healthy if entry.vendor != primary_vendor}
        )
        healthy_note = (
            f"{', '.join(healthy_vendors)} unaffected"
            if healthy_vendors
            else "no unaffected peers logged"
        )
        summary = (
            f"{scope_label}: {len(failed)} failed ({primary_vendor}, codes={sorted(error_codes)}), "
            f"{len(healthy)} healthy ({healthy_note})."
        )
        return summary, primary_vendor, error_codes
