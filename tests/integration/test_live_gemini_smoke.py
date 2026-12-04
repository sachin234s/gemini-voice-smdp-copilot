"""Opt-in Live Gemini 3.8 Live API Smoke Test (requires GEMINI_API_KEY)."""

from __future__ import annotations

import os

import pytest

from rspm_voice_noc.voice.gemini_live import GeminiLiveSessionAdapter


@pytest.mark.live_gemini
async def test_live_gemini_text_turn_smoke() -> None:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        pytest.skip("GEMINI_API_KEY not set")

    async with GeminiLiveSessionAdapter.connect(api_key=api_key) as session:
        await session.send_text("Check Maharashtra Vendor X ES9+ failures briefly.")
        got_audio_or_transcript = False
        async for ev in session.receive_events():
            if ev["type"] in ("audio", "output_transcript", "tool_call"):
                got_audio_or_transcript = True
            if ev["type"] == "turn_complete":
                break
        assert got_audio_or_transcript is True
