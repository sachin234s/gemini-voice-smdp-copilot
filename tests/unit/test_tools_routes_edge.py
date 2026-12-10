"""Unit & API edge-case tests closing coverage gaps in tools, routes, vault, and cache."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.cache import BoundedTtlCache
from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.main import create_app
from rspm_voice_noc.config import Settings
from rspm_voice_noc.domain.exceptions import NotFoundError
from rspm_voice_noc.domain.models import EccCurve, EsLogEntry, SgpMode
from rspm_voice_noc.voice.gemini_live import GeminiLiveSessionAdapter
from rspm_voice_noc.voice.tools import AgentToolDispatcher


def test_agent_tool_dispatcher_full_matrix(container: AppContainer) -> None:
    dispatcher = AgentToolDispatcher(container)

    # 1. list_tca_templates tool
    res, trace = dispatcher.dispatch("list_tca_templates", {}, "corr_t1")
    assert len(res["templates"]) >= 2
    assert trace["outcome"] == "SUCCESS"

    # 2. Long error_detail (>320 chars) truncated cleanly for Gemini payload safety
    container.smdp.add_log(
        EsLogEntry(
            log_id="es9_long_err",
            timestamp_utc=datetime.now(UTC),
            interface="ES9+",
            sgp_mode=SgpMode.SGP32_IOT,
            circle="Delhi",
            vendor="Vendor Y",
            euicc_os_version="v4.5",
            status="FAILED",
            error_code="8.1.9",
            error_detail="X" * 500,
            subscriber_ref="IMSI 404101234567890",
            template_id="DL_IOT_V1",
        )
    )
    long_res, _ = dispatcher.dispatch("query_es9_logs", {"circle": "Delhi"}, "corr_t2")
    assert len(long_res["logs"][0]["error_detail"]) == 320
    assert long_res["logs"][0]["error_detail"].endswith("...")

    # 3. stage_profile_diff with NIST curve + request_crypto_sign_release blocked then allowed
    staged_res, _ = dispatcher.dispatch(
        "stage_profile_diff",
        {
            "source_template_id": "KA_5G_SA_V3",
            "target_circle": "Delhi",
            "target_vendor": "Vendor Y",
            "target_curve": "NIST P-256",
        },
        "corr_t3",
    )
    staging_id = staged_res["staged_diff"]["staging_id"]
    assert staged_res["staged_diff"]["new_curve"] == EccCurve.NIST_P256.value

    blocked_res, blocked_trace = dispatcher.dispatch(
        "request_crypto_sign_release",
        {"staging_id": staging_id},
        "corr_t3",
    )
    assert blocked_res["blocked"] is True
    assert blocked_trace["outcome"] == "BLOCKED"

    diff = container.tca.get_staged_diff(staging_id)
    tok = container.hitl.approve_staging(
        diff=diff,
        mfa_pin="258096",
        approver_id="noc_lead",
        audit_port=container.audit,
        correlation_id="corr_t3",
    )
    rel_res, rel_trace = dispatcher.dispatch(
        "request_crypto_sign_release",
        {"staging_id": staging_id, "mfa_token_id": tok.token_id},
        "corr_t3",
    )
    assert rel_trace["outcome"] == "SUCCESS"
    assert rel_res["release"]["es2_release_order_id"].startswith("ES2_REL_")

    # 4. Unknown tool and malformed exception paths
    unk_res, unk_trace = dispatcher.dispatch("nonexistent_tool", {}, "corr_t4")
    assert "Unknown tool" in unk_res["error"]
    assert unk_trace["outcome"] == "UNKNOWN_TOOL"

    err_res, err_trace = dispatcher.dispatch("stage_profile_diff", {}, "corr_t5")
    assert "Tool execution error" in err_res["error"]
    assert err_trace["outcome"] == "ERROR"


def test_http_routes_health_certs_404_and_409_tamper(container: AppContainer) -> None:
    app = create_app(settings=container.settings, container=container)
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    certs = client.get("/api/certs?vendor=Vendor%20X")
    assert certs.status_code == 200
    assert len(certs.json()["certificates"]) >= 1

    # 404 negative paths
    assert client.post("/api/certs/unknown_alias/rotate").status_code == 404
    assert (
        client.post("/api/smdp/verify-download", json={"template_id": "NO_SUCH"}).status_code
        == 404
    )
    assert client.get("/api/staged/stg_missing").status_code == 404
    assert (
        client.post(
            "/api/staged",
            json={
                "source_template_id": "NO_SUCH",
                "target_circle": "Maharashtra",
                "target_vendor": "Vendor X",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/hitl/approve",
            json={"staging_id": "stg_missing", "mfa_pin": "258096"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/hitl/release",
            json={"staging_id": "stg_missing", "token_id": "mfa_x"},
        ).status_code
        == 404
    )

    # 409 Tamper detection over /api/hitl/release
    stg_res = client.post(
        "/api/staged",
        json={
            "source_template_id": "KA_5G_SA_V3",
            "target_circle": "Maharashtra",
            "target_vendor": "Vendor X",
        },
    ).json()["staged_diff"]
    staging_id = stg_res["staging_id"]
    tok = client.post(
        "/api/hitl/approve",
        json={"staging_id": staging_id, "mfa_pin": "258096", "execute_immediately": False},
    ).json()["token"]

    tampered = container.tca.get_staged_diff(staging_id).model_copy(
        update={"diff_sha256": "0" * 64}
    )
    container.tca.replace_staged_diff_for_test(tampered)

    tamper_res = client.post(
        "/api/hitl/release",
        json={"staging_id": staging_id, "token_id": tok["token_id"]},
    )
    assert tamper_res.status_code == 409


def test_cache_and_crypto_vault_edge_cases(container: AppContainer) -> None:
    with pytest.raises(ValueError):
        BoundedTtlCache(maxsize=0)

    cache: BoundedTtlCache[int] = BoundedTtlCache(maxsize=2, ttl_seconds=60.0)
    cache.set("a", 1)
    assert cache.size() == 1
    cache.invalidate_all()
    assert cache.size() == 0

    with pytest.raises(NotFoundError):
        container.crypto.rotate_certificate("no_such_cert")
    assert container.crypto.verify_signature(EccCurve.NIST_P256, "abc", "not-hex") is False


def test_prelaunch_web_pages_assets_and_custom_404(container: AppContainer) -> None:
    app = create_app(settings=container.settings, container=container)
    client = TestClient(app)

    for path in (
        "/",
        "/privacy.html",
        "/terms.html",
        "/robots.txt",
        "/sitemap.xml",
        "/favicon.svg",
        "/favicon.ico",
        "/assets/og-preview.png",
    ):
        res = client.get(path)
        assert res.status_code == 200, f"Expected 200 on {path}, got {res.status_code}"

    html_404 = client.get("/does-not-exist", headers={"Accept": "text/html"})
    assert html_404.status_code == 404
    assert "404 — Route Not Found" in html_404.text

    api_404 = client.get("/api/does-not-exist", headers={"Accept": "text/html"})
    assert api_404.status_code == 404
    assert api_404.json()["detail"] == "Not Found"


@pytest.mark.asyncio
async def test_vertexai_enterprise_mode_config_health_ws_and_adapter(
    container: AppContainer,
) -> None:
    vertex_settings = Settings(
        use_vertexai=True,
        vertexai_project="gemini-voice-smdp-copilot",
        vertexai_location="asia-south1",
        gemini_api_key="",
        data_dir=container.settings.data_dir,
    )
    assert vertex_settings.gemini_backend_name() == "vertexai"
    assert vertex_settings.is_gemini_configured() is True

    app = create_app(
        settings=vertex_settings,
        container=AppContainer.build(vertex_settings, in_memory=True),
    )
    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["gemini_backend"] == "vertexai"
    assert body["vertexai_location"] == "asia-south1"
    assert body["gemini_configured"] is True

    missing_proj_settings = Settings(
        use_vertexai=True,
        vertexai_project="",
        gemini_api_key="",
        data_dir=container.settings.data_dir,
    )
    assert missing_proj_settings.is_gemini_configured() is False
    bad_container = AppContainer.build(missing_proj_settings, in_memory=True)
    bad_app = create_app(settings=missing_proj_settings, container=bad_container)
    bad_client = TestClient(bad_app)
    with bad_client.websocket_connect("/ws/voice") as ws:
        err = ws.receive_json()
        assert err["type"] == "error"
        assert "VERTEXAI_PROJECT" in err["message"]

    with pytest.raises(ValueError, match="VERTEXAI_PROJECT"):
        async with GeminiLiveSessionAdapter.connect(use_vertexai=True, vertexai_project=""):
            pass

    @asynccontextmanager
    async def fake_connect(**kwargs: object):
        yield MagicMock()

    mock_client = MagicMock()
    mock_client.aio.live.connect = fake_connect
    with patch("rspm_voice_noc.voice.gemini_live.genai.Client", return_value=mock_client) as ctor:
        async with GeminiLiveSessionAdapter.connect(
            use_vertexai=True,
            vertexai_project="gemini-voice-smdp-copilot",
            vertexai_location="asia-south1",
            model="gemini-3.8-live",
        ) as session:
            assert isinstance(session, GeminiLiveSessionAdapter)
        ctor.assert_called_once_with(
            vertexai=True,
            project="gemini-voice-smdp-copilot",
            location="asia-south1",
        )
