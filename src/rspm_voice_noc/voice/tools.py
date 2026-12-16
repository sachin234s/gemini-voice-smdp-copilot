"""Gemini 3.8 Live tool declarations and policy-guarded tool dispatcher."""

from __future__ import annotations

import time
from typing import Any

from google.genai import types

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.domain.exceptions import RspmError
from rspm_voice_noc.domain.models import EccCurve, HitlTier
from rspm_voice_noc.voice.agentic_planner import (
    AutonomousNocInvestigator,
    evaluate_tca_candidate,
)

SYSTEM_INSTRUCTION = (
    "You are the RSPM Voice NOC Co-Pilot for Indian Telecom NOC war-rooms and Field IoT.\n"
    "- You natively understand Hinglish (Hindi + English), Kanglish (Kannada slang + English, "
    "e.g. 'check maadi', 'yak fail aagtide'), and standard English telecom jargon.\n"
    "- Always respond in clean Roman/Latin script for Hinglish and Kanglish "
    "(e.g. 'Maine stage kar diya hai'), never Devanagari or Kannada scripts, so live NOC "
    "transcripts remain crisp and uniform for every engineer.\n"
    "- Keep spoken responses concise (2 short sentences max), suited for a noisy NOC bridge.\n"
    "- NEVER repeat an identical answer or prompt from earlier in the session. If audio is "
    "unclear or empty background noise, ask one brief clarifying question once and wait.\n"
    "- Support mid-sentence interruptions gracefully: pivot immediately to new instructions.\n"
    "- When given a broad goal ('why are activations dropping?', 'find root cause and plan'), "
    "call run_autonomous_investigation to check blast radius, certs, dry-runs, and risks.\n"
    "- Follow the 3-Tier Safety Boundary strictly:\n"
    "  - Tier 1 (Autonomous Read): query_es9_logs, check_hsm_cert, list_tca_templates, "
    "dry_run_tca_candidate.\n"
    "  - Tier 2 (Sandbox Stage + Spoken Read-Back): When fixing a curve mismatch "
    "(e.g. secp256r1 -> brainpoolP256r1), call stage_profile_diff and read the staged "
    "template ID, curve change, and diff summary aloud.\n"
    "  - Tier 3 (Hard Out-of-Band MFA Lock): NEVER claim you signed/released via voice. "
    "Tell the engineer to enter their L2 MFA PIN in the HITL Console to unlock HSM signing."
)


def build_tool_declarations() -> list[types.FunctionDeclaration]:
    """Return typed Gemini Live function declarations."""
    return [
        types.FunctionDeclaration(
            name="query_es9_logs",
            description="Query scrubbed ES2+/ES9+/eIM eSIM provisioning transaction logs.",
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "circle": types.Schema(
                        type=types.Type.STRING,
                        description="Telecom circle, e.g. Maharashtra or Karnataka",
                    ),
                    "vendor": types.Schema(
                        type=types.Type.STRING,
                        description="eUICC vendor name, e.g. Vendor X, Thales, G+D",
                    ),
                    "status": types.Schema(
                        type=types.Type.STRING,
                        description="Transaction status filter: FAILED or SUCCESS",
                    ),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="check_hsm_cert",
            description="Check HSM (PKCS#11) and PKCS#12 certificate health and expiry.",
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "vendor": types.Schema(
                        type=types.Type.STRING,
                        description="Optional vendor filter, e.g. Vendor X",
                    ),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="list_tca_templates",
            description="List available TCA v3.3 base and regional eSIM profile templates.",
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(type=types.Type.OBJECT, properties={}),
        ),
        types.FunctionDeclaration(
            name="stage_profile_diff",
            description=(
                "Clone a TCA template into sandbox with updated circle, vendor, and ECC curve. "
                "Requires spoken read-back confirmation afterwards."
            ),
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "source_template_id": types.Schema(
                        type=types.Type.STRING,
                        description="Source template ID, e.g. KA_5G_SA_V3",
                    ),
                    "target_circle": types.Schema(
                        type=types.Type.STRING,
                        description="Target telecom circle, e.g. Maharashtra",
                    ),
                    "target_vendor": types.Schema(
                        type=types.Type.STRING,
                        description="Target eUICC vendor, e.g. Vendor X",
                    ),
                    "target_curve": types.Schema(
                        type=types.Type.STRING,
                        description="ECC curve: secp256r1 or brainpoolP256r1",
                    ),
                },
                required=["source_template_id", "target_circle", "target_vendor", "target_curve"],
            ),
        ),
        types.FunctionDeclaration(
            name="request_crypto_sign_release",
            description=(
                "Tier-3 privileged action to sign & release a staged profile. "
                "Blocked unless an out-of-band L2 MFA approval token is provided."
            ),
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "staging_id": types.Schema(type=types.Type.STRING),
                    "mfa_token_id": types.Schema(type=types.Type.STRING),
                },
                required=["staging_id"],
            ),
        ),
        types.FunctionDeclaration(
            name="dry_run_tca_candidate",
            description=(
                "Run a sandbox dry-run compatibility check on a TCA template candidate against "
                "eUICC OS curve requirements, SGP.32 slice support, NVM regressions, and PKI certs."
            ),
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "candidate_template_id": types.Schema(type=types.Type.STRING),
                    "target_vendor": types.Schema(type=types.Type.STRING),
                    "target_curve": types.Schema(type=types.Type.STRING),
                },
                required=["candidate_template_id", "target_vendor", "target_curve"],
            ),
        ),
        types.FunctionDeclaration(
            name="run_autonomous_investigation",
            description=(
                "Execute multi-step autonomous root-cause investigation: correlate telemetry blast "
                "radius, inspect HSM certs, dry-run all template candidates, and stage a safe fix."
            ),
            behavior=types.Behavior.NON_BLOCKING,
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "goal": types.Schema(
                        type=types.Type.STRING,
                        description="High-level NOC investigation goal from the engineer",
                    ),
                },
                required=["goal"],
            ),
        ),
    ]


class AgentToolDispatcher:
    """Executes voice agent tool calls through RedactionGateway and HitlPolicyEngine."""

    def __init__(self, container: AppContainer) -> None:
        self._c = container

    def dispatch(
        self,
        name: str,
        args: dict[str, Any],
        correlation_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Execute a named tool call and return (model_response, ui_trace_event)."""
        t0 = time.perf_counter()
        tier = HitlTier.TIER1_AUTO_READ
        extra_ui: dict[str, Any] = {}

        try:
            if name == "query_es9_logs":
                bounded_limit = max(1, min(int(args.get("limit", 10)), 20))
                raw_logs = self._c.smdp.query_logs(
                    circle=args.get("circle"),
                    vendor=args.get("vendor"),
                    status=args.get("status"),
                    limit=bounded_limit,
                )
                scrubbed: list[dict[str, Any]] = []
                for item in raw_logs:
                    dumped = self._c.redactor.scrub_log_entry(item).model_dump(mode="json")
                    detail = str(dumped.get("error_detail", ""))
                    if len(detail) > 320:
                        dumped["error_detail"] = detail[:317] + "..."
                    scrubbed.append(dumped)
                payload: dict[str, Any] = {"count": len(scrubbed), "logs": scrubbed}
            elif name == "check_hsm_cert":
                certs = [
                    c.model_dump(mode="json")
                    for c in self._c.crypto.check_certificates(vendor=args.get("vendor"))
                ]
                payload = {"certificates": certs}
            elif name == "list_tca_templates":
                tpls = [t.model_dump(mode="json") for t in self._c.tca.list_templates()]
                payload = {"templates": tpls}
            elif name == "stage_profile_diff":
                tier = HitlTier.TIER2_SPOKEN_READBACK_STAGE
                curve_raw = str(args.get("target_curve", EccCurve.BRAINPOOL_P256R1.value))
                curve = self._parse_curve(curve_raw)
                staged = self._c.tca.stage_clone_diff(
                    source_template_id=str(args["source_template_id"]),
                    target_circle=str(args["target_circle"]),
                    target_vendor=str(args["target_vendor"]),
                    target_curve=curve,
                )
                staged_dict = staged.model_dump(mode="json")
                payload = {
                    "staged_diff": staged_dict,
                    "readback_required": True,
                    "next_step": "Read diff_summary aloud and request L2 MFA PIN in HITL console.",
                }
                extra_ui["staged_diff"] = staged_dict
            elif name == "dry_run_tca_candidate":
                tpl = self._c.tca.get_template(str(args["candidate_template_id"]))
                curve = self._parse_curve(
                    str(args.get("target_curve", EccCurve.BRAINPOOL_P256R1.value))
                )
                recent_codes = {
                    e.error_code
                    for e in self._c.smdp.query_logs(limit=20)
                    if e.status == "FAILED" and e.error_code
                }
                ev = evaluate_tca_candidate(
                    self._c, tpl, str(args.get("target_vendor", "Vendor X")), curve, recent_codes
                )
                payload = {"evaluation": ev.model_dump(mode="json")}
            elif name == "run_autonomous_investigation":
                tier = HitlTier.TIER2_SPOKEN_READBACK_STAGE
                report = AutonomousNocInvestigator(self._c).investigate(
                    goal=str(args.get("goal", "Investigate recent outage")),
                    auto_stage=True,
                    correlation_id=correlation_id,
                )
                report_dict = report.model_dump(mode="json")
                payload = {"investigation": report_dict}
                extra_ui["investigation"] = report_dict
                if report_dict.get("staged_diff") is not None:
                    extra_ui["staged_diff"] = report_dict["staged_diff"]
            elif name == "request_crypto_sign_release":
                tier = HitlTier.TIER3_HARD_MFA_SIGN
                release = self._c.hitl.authorize_and_release(
                    staging_id=str(args["staging_id"]),
                    token_id=args.get("mfa_token_id"),
                    tca_port=self._c.tca,
                    crypto_port=self._c.crypto,
                    smdp_port=self._c.smdp,
                    audit_port=self._c.audit,
                    correlation_id=correlation_id,
                    actor="voice_agent",
                )
                payload = {"release": release.model_dump(mode="json")}
                extra_ui["release"] = payload["release"]
            else:
                payload = {"error": f"Unknown tool: {name}"}

            outcome = "SUCCESS" if "error" not in payload else "UNKNOWN_TOOL"
        except RspmError as exc:
            outcome = "BLOCKED"
            payload = {"blocked": True, "error": str(exc)}
        except Exception as exc:
            outcome = "ERROR"
            payload = {"error": f"Tool execution error: {exc}"}

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        scrubbed_payload = self._c.redactor.scrub_value(payload)

        if name not in ("request_crypto_sign_release", "run_autonomous_investigation"):
            self._c.audit.append(
                correlation_id=correlation_id,
                actor="voice_agent",
                tier=tier,
                action=name,
                outcome=outcome,
                details={"args": self._c.redactor.scrub_value(args), "latency_ms": elapsed_ms},
            )

        trace_event: dict[str, Any] = {
            "type": "tool_trace",
            "tool": name,
            "tier": tier.value,
            "outcome": outcome,
            "latency_ms": elapsed_ms,
            "args": args,
            "result": scrubbed_payload,
            **extra_ui,
        }
        return scrubbed_payload, trace_event

    @staticmethod
    def _parse_curve(raw: str) -> EccCurve:
        norm = raw.strip().lower()
        if "brainpool" in norm:
            return EccCurve.BRAINPOOL_P256R1
        return EccCurve.NIST_P256
