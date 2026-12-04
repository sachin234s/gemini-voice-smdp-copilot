"""Integration Harness 4: Bidirectional WebSocket Voice Relay & Barge-In."""

from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.main import create_app
from tests.conftest import FakeLiveVoiceSession, fake_session_cm


def test_ws_voice_relay_audio_tool_call_and_barge_in(container: AppContainer) -> None:
    audio_out = base64.b64encode(b"\x01\x02" * 160).decode("ascii")
    fake = FakeLiveVoiceSession(
        scripted_events=[
            {"type": "input_transcript", "text": "Maharashtra SGP.32 logs check maadi"},
            {
                "type": "tool_call",
                "calls": [
                    {
                        "id": "call_1",
                        "name": "query_es9_logs",
                        "args": {"circle": "Maharashtra", "vendor": "Vendor X", "status": "FAILED"},
                    }
                ],
            },
            {"type": "audio", "data_b64": audio_out},
            {"type": "barge_in"},
            {"type": "output_transcript", "text": "Switched to Vendor X ASN.1 details."},
            None,
        ]
    )
    app = create_app(
        settings=container.settings,
        container=container,
        live_session_factory=lambda: fake_session_cm(fake),
    )
    client = TestClient(app)

    received: list[dict[str, object]] = []
    with client.websocket_connect("/ws/voice") as ws:
        pcm_in = base64.b64encode(b"\x00\x01" * 160).decode("ascii")
        ws.send_json({"type": "audio", "data_b64": pcm_in})
        while True:
            try:
                received.append(ws.receive_json())
            except Exception:
                break

    types_seen = [m["type"] for m in received]
    assert "session_ready" in types_seen
    assert "tool_trace" in types_seen
    assert "latency" in types_seen
    assert "audio" in types_seen
    assert "barge_in" in types_seen
    assert len(fake.sent_audio) == 1
    assert fake.tool_responses[0]["name"] == "query_es9_logs"


def test_ws_voice_returns_clean_error_without_api_key(container: AppContainer) -> None:
    app = create_app(settings=container.settings, container=container)
    client = TestClient(app)
    with client.websocket_connect("/ws/voice") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert "GEMINI_API_KEY" in msg["message"]
