"""Opt-in Live Gemini 3.8 Live API Smoke Test (requires GEMINI_API_KEY)."""

from __future__ import annotations

import os

import pytest

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.config import Settings
from rspm_voice_noc.voice.gemini_live import GeminiLiveSessionAdapter
from rspm_voice_noc.voice.tools import AgentToolDispatcher


@pytest.mark.live_gemini
async def test_live_gemini_text_turn_smoke() -> None:
    settings = Settings()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip() or settings.gemini_api_key.strip()
    if not api_key:
        pytest.skip("GEMINI_API_KEY not set")

    c = AppContainer.build(settings, in_memory=True)
    dispatcher = AgentToolDispatcher(c)
    try:
        async with GeminiLiveSessionAdapter.connect(api_key=api_key) as session:
            await session.send_text("Check Maharashtra Vendor X ES9+ failures briefly.")
            got_tool = False
            got_response_after_tool = False
            async for ev in session.receive_events():
                if ev["type"] == "tool_call":
                    got_tool = True
                    for call in ev["calls"]:
                        resp, _ = dispatcher.dispatch(
                            str(call["name"]),
                            dict(call.get("args") or {}),
                            correlation_id="live_smoke",
                        )
                        await session.send_tool_response(str(call["id"]), str(call["name"]), resp)
                elif ev["type"] in ("audio", "output_transcript"):
                    got_response_after_tool = True
                if ev["type"] == "turn_complete" and got_response_after_tool:
                    break
            assert got_tool is True
            assert got_response_after_tool is True
    finally:
        c.close()
