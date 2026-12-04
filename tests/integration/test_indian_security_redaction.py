"""Integration Harness 3: Indian DPDP/CERT-In Redaction & Security Headers."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.main import create_app
from rspm_voice_noc.domain.models import EsLogEntry, SgpMode
from rspm_voice_noc.voice.tools import AgentToolDispatcher


def test_zero_pii_leakage_across_agent_and_http(container: AppContainer) -> None:
    raw_imsi = "404457778889990"
    raw_msisdn = "+919900112233"
    raw_ki = "aabbccddeeff00112233445566778899"
    container.smdp.add_log(
        EsLogEntry(
            log_id="es9_secret_test",
            timestamp_utc=datetime.now(UTC),
            interface="ES9+",
            sgp_mode=SgpMode.SGP32_IOT,
            circle="Maharashtra",
            vendor="Vendor X",
            euicc_os_version="v4.2-IoT",
            status="FAILED",
            error_code="8.1.1",
            error_detail=f"Failure for IMSI {raw_imsi} Ki={raw_ki}",
            subscriber_ref=f"MSISDN {raw_msisdn}",
            template_id="MH_IOT_V2",
        )
    )

    dispatcher = AgentToolDispatcher(container)
    tool_resp, trace = dispatcher.dispatch(
        "query_es9_logs",
        {"circle": "Maharashtra", "vendor": "Vendor X"},
        correlation_id="corr_pii",
    )
    serialized = str(tool_resp) + str(trace)
    for secret in (raw_imsi, raw_msisdn, "9900112233", raw_ki):
        assert secret not in serialized

    app = create_app(settings=container.settings, container=container)
    client = TestClient(app)
    res = client.get("/api/logs?circle=Maharashtra")
    assert res.status_code == 200
    assert raw_imsi not in res.text
    assert raw_ki not in res.text
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert container.audit.verify_chain() is True
