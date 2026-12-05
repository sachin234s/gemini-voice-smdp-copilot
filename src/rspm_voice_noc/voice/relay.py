"""Bidirectional WebSocket relay connecting NOC browser UI to LiveVoiceSessionPort."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import time
import uuid
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from rspm_voice_noc.ports.interfaces import LiveVoiceSessionPort
from rspm_voice_noc.voice.tools import AgentToolDispatcher

MAX_AUDIO_B64_CHARS = 262_144
MAX_TEXT_CHARS = 2000
MAX_WS_MESSAGES_PER_SEC = 50


async def run_voice_relay(
    websocket: WebSocket,
    live_session: LiveVoiceSessionPort,
    dispatcher: AgentToolDispatcher,
) -> None:
    """Pump client audio/text to live_session and stream audio, barge-in & tool traces back."""
    correlation_id = f"ws_{uuid.uuid4().hex[:10]}"
    last_input_ts = time.perf_counter()
    first_audio_reported = False
    window_start = time.monotonic()
    frames_in_window = 0

    async def client_to_gemini() -> None:
        nonlocal last_input_ts, first_audio_reported, window_start, frames_in_window
        while True:
            msg: dict[str, Any] = await websocket.receive_json()
            now = time.monotonic()
            if now - window_start >= 1.0:
                window_start = now
                frames_in_window = 0
            frames_in_window += 1
            if frames_in_window > MAX_WS_MESSAGES_PER_SEC:
                await websocket.send_json(
                    {"type": "error", "message": "WebSocket frame rate limit exceeded; slow down."}
                )
                continue

            msg_type = msg.get("type")
            if msg_type == "audio":
                b64 = msg.get("data_b64", "")
                if not isinstance(b64, str) or len(b64) > MAX_AUDIO_B64_CHARS:
                    await websocket.send_json({"type": "error", "message": "Audio chunk too large"})
                    continue
                if b64:
                    pcm = base64.b64decode(b64)
                    last_input_ts = time.perf_counter()
                    first_audio_reported = False
                    await live_session.send_audio(pcm)
            elif msg_type == "text":
                text = str(msg.get("text", "")).strip()
                if len(text) > MAX_TEXT_CHARS:
                    text = text[:MAX_TEXT_CHARS]
                if text:
                    last_input_ts = time.perf_counter()
                    first_audio_reported = False
                    await live_session.send_text(text)
            elif msg_type == "audio_end":
                send_end = getattr(live_session, "send_audio_end", None)
                if callable(send_end):
                    await send_end()

    async def gemini_to_client() -> None:
        nonlocal first_audio_reported
        async for ev in live_session.receive_events():
            ev_type = ev.get("type")
            if ev_type == "audio":
                if not first_audio_reported:
                    first_audio_reported = True
                    latency_ms = round((time.perf_counter() - last_input_ts) * 1000.0, 1)
                    await websocket.send_json({"type": "latency", "ms": latency_ms})
                await websocket.send_json(ev)
            elif ev_type == "tool_call":
                for call in ev.get("calls", []):
                    result, trace_event = dispatcher.dispatch(
                        name=str(call["name"]),
                        args=dict(call.get("args") or {}),
                        correlation_id=correlation_id,
                    )
                    await websocket.send_json(trace_event)
                    await live_session.send_tool_response(
                        call_id=str(call.get("id", "")),
                        name=str(call["name"]),
                        response=result,
                    )
            else:
                await websocket.send_json(ev)

    await websocket.send_json({"type": "session_ready", "correlation_id": correlation_id})

    tasks = [
        asyncio.create_task(client_to_gemini()),
        asyncio.create_task(gemini_to_client()),
    ]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            exc = t.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                raise exc
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await t
        with contextlib.suppress(Exception):
            await websocket.close()
