"""Gemini 3.8 Live session adapter implementing LiveVoiceSessionPort."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import websockets.exceptions
from google import genai
from google.genai import types

from rspm_voice_noc.voice.tools import SYSTEM_INSTRUCTION, build_tool_declarations


class GeminiLiveSessionAdapter:
    """Wraps a google-genai Live async session into normalized event dictionaries."""

    def __init__(self, session: Any) -> None:
        self._session = session

    @classmethod
    @asynccontextmanager
    async def connect(
        cls,
        api_key: str = "",
        model: str = "gemini-3.8-live",
        *,
        use_vertexai: bool = False,
        vertexai_project: str = "",
        vertexai_location: str = "asia-south1",
    ) -> AsyncIterator[GeminiLiveSessionAdapter]:
        """Open a bidirectional Gemini Live session via Developer API or Vertex AI ADC."""
        if use_vertexai:
            if not vertexai_project.strip():
                raise ValueError("VERTEXAI_PROJECT is required when USE_VERTEXAI=true")
            client = genai.Client(
                vertexai=True,
                project=vertexai_project.strip(),
                location=vertexai_location.strip() or "asia-south1",
            )
        else:
            client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(api_version="v1beta"),
            )
        config = types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            system_instruction=types.Content(
                parts=[types.Part(text=SYSTEM_INSTRUCTION)],
            ),
            tools=[types.Tool(function_declarations=build_tool_declarations())],
        )
        async with client.aio.live.connect(model=model, config=config) as session:
            yield cls(session)

    async def send_audio(self, pcm_bytes: bytes) -> None:
        """Stream raw 16kHz 16-bit mono PCM audio chunk to Gemini Live."""
        await self._session.send_realtime_input(
            audio=types.Blob(data=pcm_bytes, mime_type="audio/pcm;rate=16000"),
        )

    async def send_audio_end(self) -> None:
        """Signal Hybrid VAD end-of-speech burst."""
        await self._session.send_realtime_input(audio_stream_end=True)

    async def send_text(self, text: str) -> None:
        """Send real-time text input turn."""
        await self._session.send_realtime_input(text=text)

    async def send_tool_response(
        self,
        call_id: str,
        name: str,
        response: dict[str, Any],
    ) -> None:
        """Send FunctionResponse back into the live audio session."""
        await self._session.send_tool_response(
            function_responses=[
                types.FunctionResponse(id=call_id, name=name, response=response),
            ],
        )

    async def receive_events(self) -> AsyncIterator[dict[str, Any]]:
        """Yield normalized events across all turns until the Live session closes."""
        try:
            while True:
                got_msg = False
                async for msg in self._session.receive():
                    got_msg = True
                    content = getattr(msg, "server_content", None)
                    if content is not None:
                        if getattr(content, "interrupted", False) is True:
                            yield {"type": "barge_in"}

                        model_turn = getattr(content, "model_turn", None)
                        if model_turn and getattr(model_turn, "parts", None):
                            for part in model_turn.parts:
                                inline_data = getattr(part, "inline_data", None)
                                if inline_data and getattr(inline_data, "data", None):
                                    raw = inline_data.data
                                    b64 = (
                                        base64.b64encode(raw).decode("ascii")
                                        if isinstance(raw, (bytes, bytearray))
                                        else str(raw)
                                    )
                                    yield {"type": "audio", "data_b64": b64}

                        in_tr = getattr(content, "input_transcription", None)
                        if in_tr and getattr(in_tr, "text", None):
                            yield {"type": "input_transcript", "text": in_tr.text}

                        out_tr = getattr(content, "output_transcription", None)
                        if out_tr and getattr(out_tr, "text", None):
                            yield {"type": "output_transcript", "text": out_tr.text}

                        if getattr(content, "turn_complete", False) is True:
                            yield {"type": "turn_complete"}

                    tool_call = getattr(msg, "tool_call", None)
                    if tool_call and getattr(tool_call, "function_calls", None):
                        calls = [
                            {
                                "id": str(getattr(c, "id", "")),
                                "name": str(getattr(c, "name", "")),
                                "args": dict(getattr(c, "args", {}) or {}),
                            }
                            for c in tool_call.function_calls
                        ]
                        yield {"type": "tool_call", "calls": calls}
                if not got_msg:
                    break
        except websockets.exceptions.ConnectionClosed:
            return
