"""HTTP and WebSocket endpoints for the RSPM Voice NOC Co-Pilot."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket
from pydantic import BaseModel, Field

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.domain.exceptions import (
    AuthenticationError,
    NotFoundError,
    PolicyViolationError,
    TamperDetectedError,
)
from rspm_voice_noc.domain.models import EccCurve, HitlTier
from rspm_voice_noc.voice.agentic_planner import AutonomousNocInvestigator
from rspm_voice_noc.voice.gemini_live import GeminiLiveSessionAdapter
from rspm_voice_noc.voice.relay import run_voice_relay
from rspm_voice_noc.voice.tools import AgentToolDispatcher

router = APIRouter()


class StageDiffRequest(BaseModel):
    """Request body for sandbox TCA template cloning & staging."""

    source_template_id: str = Field(default="KA_5G_SA_V3", min_length=2, max_length=64)
    target_circle: str = Field(min_length=2, max_length=64)
    target_vendor: str = Field(min_length=2, max_length=64)
    target_curve: EccCurve = EccCurve.BRAINPOOL_P256R1


class HitlApproveRequest(BaseModel):
    """Out-of-band L2 MFA approval payload."""

    staging_id: str = Field(min_length=4, max_length=64)
    mfa_pin: str = Field(min_length=4, max_length=16)
    approver_id: str = Field(default="noc_lead_sachin", min_length=2, max_length=64)
    execute_immediately: bool = Field(default=True)


class HitlReleaseRequest(BaseModel):
    """Explicit Tier-3 release using an already minted approval token."""

    staging_id: str = Field(min_length=4, max_length=64)
    token_id: str | None = Field(default=None)


class VerifyDownloadRequest(BaseModel):
    """Request to run a simulated ES9+/eIM verification download against a template."""

    template_id: str = Field(min_length=2, max_length=64)


class ScenarioSwitchRequest(BaseModel):
    """Request to switch simulator outage scenario."""

    scenario: str = Field(min_length=3, max_length=64)


class AutonomousInvestigateRequest(BaseModel):
    """Goal-driven autonomous NOC investigation request."""

    goal: str = Field(min_length=4, max_length=400)
    auto_stage: bool = Field(default=True)


def _container(request: Request) -> AppContainer:
    return request.app.state.container  # type: ignore[no-any-return]


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    """Return service health and Indian region / mode metadata."""
    c = _container(request)
    return {
        "status": "ok",
        "rspm_mode": c.settings.rspm_mode,
        "gcp_region": c.settings.gcp_region,
        "gemini_model": c.settings.gemini_live_model,
        "gemini_backend": c.settings.gemini_backend_name(),
        "vertexai_location": c.settings.vertexai_location if c.settings.use_vertexai else None,
        "gemini_configured": c.settings.is_gemini_configured(),
    }


@router.get("/api/logs")
def get_logs(
    request: Request,
    circle: str | None = None,
    vendor: str | None = None,
    status: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Return PII-scrubbed ES2+/ES9+/eIM transaction logs."""
    c = _container(request)
    raw = c.smdp.query_logs(circle=circle, vendor=vendor, status=status, limit=limit)
    scrubbed = [c.redactor.scrub_log_entry(item).model_dump(mode="json") for item in raw]
    c.audit.append(
        correlation_id=f"http_{uuid.uuid4().hex[:8]}",
        actor="noc_console",
        tier=HitlTier.TIER1_AUTO_READ,
        action="query_es9_logs",
        outcome="SUCCESS",
        details={"circle": circle, "vendor": vendor, "count": len(scrubbed)},
    )
    return {"count": len(scrubbed), "logs": scrubbed}


@router.get("/api/templates")
def get_templates(request: Request) -> dict[str, Any]:
    """List TCA v3.3 templates."""
    c = _container(request)
    return {"templates": [t.model_dump(mode="json") for t in c.tca.list_templates()]}


@router.get("/api/certs")
def get_certs(request: Request, vendor: str | None = None) -> dict[str, Any]:
    """Inspect HSM (PKCS#11) / PKCS#12 certificates."""
    c = _container(request)
    certs = [cert.model_dump(mode="json") for cert in c.crypto.check_certificates(vendor=vendor)]
    return {"certificates": certs}


@router.post("/api/certs/{cert_alias}/rotate")
def rotate_cert(request: Request, cert_alias: str) -> dict[str, Any]:
    """Simulate scheduling/completing PKCS#12 or HSM certificate rotation."""
    c = _container(request)
    try:
        rotated = c.crypto.rotate_certificate(cert_alias)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    c.audit.append(
        correlation_id=f"cert_{uuid.uuid4().hex[:8]}",
        actor="noc_engineer",
        tier=HitlTier.TIER1_AUTO_READ,
        action="rotate_certificate",
        outcome="ROTATED_180D",
        details={"cert_alias": cert_alias, "days_remaining": rotated.days_remaining},
    )
    return {"certificate": rotated.model_dump(mode="json")}


@router.post("/api/smdp/verify-download")
def verify_smdp_download(request: Request, body: VerifyDownloadRequest) -> dict[str, Any]:
    """Run a simulated ES9+/eIM download test to verify a fix on the eUICC."""
    c = _container(request)
    try:
        tpl = c.tca.get_template(body.template_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    raw_entry = c.smdp.simulate_verification_download(tpl)
    scrubbed = c.redactor.scrub_log_entry(raw_entry)
    c.audit.append(
        correlation_id=f"ver_{uuid.uuid4().hex[:8]}",
        actor="noc_engineer",
        tier=HitlTier.TIER1_AUTO_READ,
        action="verify_es9_download",
        outcome=scrubbed.status,
        details={"template_id": tpl.template_id, "log_id": scrubbed.log_id},
    )
    return {"log": scrubbed.model_dump(mode="json")}


@router.post("/api/smdp/scenario")
def switch_simulator_scenario(request: Request, body: ScenarioSwitchRequest) -> dict[str, Any]:
    """Switch active simulator telemetry between realistic NOC incident scenarios."""
    c = _container(request)
    try:
        res = c.smdp.inject_incident_scenario(body.scenario)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    c.audit.append(
        correlation_id=f"scn_{uuid.uuid4().hex[:8]}",
        actor="noc_console",
        tier=HitlTier.TIER1_AUTO_READ,
        action="switch_incident_scenario",
        outcome="SCENARIO_ACTIVE",
        details={"scenario": body.scenario},
    )
    return res


@router.post("/api/agent/investigate")
def run_autonomous_investigation(
    request: Request,
    body: AutonomousInvestigateRequest,
) -> dict[str, Any]:
    """Run Think -> Probe -> Dry-Run -> Plan autonomous NOC investigation."""
    c = _container(request)
    report = AutonomousNocInvestigator(c).investigate(
        goal=body.goal,
        auto_stage=body.auto_stage,
    )
    return {"investigation": report.model_dump(mode="json")}


@router.get("/api/staged")
def list_staged(request: Request) -> dict[str, Any]:
    """List all sandbox-staged and released TCA diffs."""
    c = _container(request)
    return {"staged_diffs": [d.model_dump(mode="json") for d in c.tca.list_staged_diffs()]}


@router.post("/api/staged")
def stage_diff(request: Request, body: StageDiffRequest) -> dict[str, Any]:
    """Stage a sandbox TCA template diff (Tier-2)."""
    c = _container(request)
    try:
        staged = c.tca.stage_clone_diff(
            source_template_id=body.source_template_id,
            target_circle=body.target_circle,
            target_vendor=body.target_vendor,
            target_curve=body.target_curve,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    c.audit.append(
        correlation_id=f"http_{uuid.uuid4().hex[:8]}",
        actor="noc_console",
        tier=HitlTier.TIER2_SPOKEN_READBACK_STAGE,
        action="stage_profile_diff",
        outcome="STAGED",
        details={"staging_id": staged.staging_id, "diff_sha256": staged.diff_sha256},
    )
    return {"staged_diff": staged.model_dump(mode="json")}


@router.get("/api/staged/{staging_id}")
def get_staged(request: Request, staging_id: str) -> dict[str, Any]:
    """Fetch staged diff details."""
    c = _container(request)
    try:
        staged = c.tca.get_staged_diff(staging_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"staged_diff": staged.model_dump(mode="json")}


@router.post("/api/hitl/approve")
def approve_hitl(request: Request, body: HitlApproveRequest) -> dict[str, Any]:
    """Out-of-band Tier-3 L2 MFA verification, optionally executing HSM sign & ES2+ release."""
    c = _container(request)
    corr_id = f"mfa_{uuid.uuid4().hex[:10]}"
    try:
        diff = c.tca.get_staged_diff(body.staging_id)
        token = c.hitl.approve_staging(
            diff=diff,
            mfa_pin=body.mfa_pin,
            approver_id=body.approver_id,
            audit_port=c.audit,
            correlation_id=corr_id,
        )
        resp: dict[str, Any] = {"token": token.model_dump(mode="json")}
        if body.execute_immediately:
            release = c.hitl.authorize_and_release(
                staging_id=body.staging_id,
                token_id=token.token_id,
                tca_port=c.tca,
                crypto_port=c.crypto,
                smdp_port=c.smdp,
                audit_port=c.audit,
                correlation_id=corr_id,
                actor=body.approver_id,
            )
            resp["release"] = release.model_dump(mode="json")
        return resp
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AuthenticationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except TamperDetectedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.post("/api/hitl/release")
def release_hitl(request: Request, body: HitlReleaseRequest) -> dict[str, Any]:
    """Execute Tier-3 sign & release using an explicit out-of-band MFA token."""
    c = _container(request)
    corr_id = f"rel_{uuid.uuid4().hex[:10]}"
    try:
        release = c.hitl.authorize_and_release(
            staging_id=body.staging_id,
            token_id=body.token_id,
            tca_port=c.tca,
            crypto_port=c.crypto,
            smdp_port=c.smdp,
            audit_port=c.audit,
            correlation_id=corr_id,
            actor="noc_console",
        )
        return {"release": release.model_dump(mode="json")}
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except TamperDetectedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PolicyViolationError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/api/audit")
def get_audit(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """Return CERT-In hash-chained audit records and chain verification flag."""
    c = _container(request)
    records = [r.model_dump(mode="json") for r in c.audit.list_records(limit=limit)]
    return {
        "chain_valid": c.audit.verify_chain(),
        "count": len(records),
        "total_records": c.audit.count_records(),
        "records": records,
    }


@router.websocket("/ws/voice")
async def voice_websocket(websocket: WebSocket) -> None:
    """Bidirectional WebSocket relay to Gemini 3.8 Live (or injected test session)."""
    await websocket.accept()
    c: AppContainer = websocket.app.state.container
    dispatcher = AgentToolDispatcher(c)
    session_factory = getattr(websocket.app.state, "live_session_factory", None)

    if session_factory is not None:
        async with session_factory() as live_session:
            await run_voice_relay(websocket, live_session, dispatcher)
        return

    if not c.settings.is_gemini_configured():
        missing_msg = (
            "VERTEXAI_PROJECT is not configured while USE_VERTEXAI=true. "
            "Set VERTEXAI_PROJECT (or disable USE_VERTEXAI and set GEMINI_API_KEY) "
            "for live audio, or use 'Run Guided 4-Turn Demo'."
            if c.settings.use_vertexai
            else "GEMINI_API_KEY is not configured on the backend. "
            "Set GEMINI_API_KEY in .env (or enable USE_VERTEXAI=true with VERTEXAI_PROJECT) "
            "for live audio, or use 'Run 4-Turn Demo Script'."
        )
        await websocket.send_json({"type": "error", "message": missing_msg})
        await websocket.close(code=1008)
        return

    try:
        async with GeminiLiveSessionAdapter.connect(
            api_key=c.settings.gemini_api_key,
            model=c.settings.gemini_live_model,
            use_vertexai=c.settings.use_vertexai,
            vertexai_project=c.settings.vertexai_project,
            vertexai_location=c.settings.vertexai_location,
        ) as live_session:
            await run_voice_relay(websocket, live_session, dispatcher)
    except Exception as exc:
        await websocket.send_json({"type": "error", "message": f"Gemini Live error: {exc}"})
        await websocket.close(code=1011)
