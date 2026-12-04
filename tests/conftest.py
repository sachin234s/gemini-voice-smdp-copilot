"""Shared pytest fixtures and deterministic FakeLiveVoiceSession."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.config import Settings, hash_mfa_pin


class FakeLiveVoiceSession:
    """Deterministic in-memory LiveVoiceSessionPort for WebSocket and E2E testing."""

    def __init__(
        self,
        scripted_events: list[dict[str, Any] | None] | None = None,
        wait_for_first_input: bool = True,
    ) -> None:
        self.sent_audio: list[bytes] = []
        self.sent_texts: list[str] = []
        self.tool_responses: list[dict[str, Any]] = []
        self._first_input = asyncio.Event()
        if not wait_for_first_input:
            self._first_input.set()
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        for ev in scripted_events or []:
            self._queue.put_nowait(ev)

    def push_event(self, event: dict[str, Any] | None) -> None:
        """Enqueue a simulated server event (None closes the stream)."""
        self._queue.put_nowait(event)

    async def send_audio(self, pcm_bytes: bytes) -> None:
        self.sent_audio.append(pcm_bytes)
        self._first_input.set()

    async def send_audio_end(self) -> None:
        pass

    async def send_text(self, text: str) -> None:
        self.sent_texts.append(text)
        self._first_input.set()

    async def send_tool_response(
        self,
        call_id: str,
        name: str,
        response: dict[str, Any],
    ) -> None:
        self.tool_responses.append({"id": call_id, "name": name, "response": response})

    async def receive_events(self) -> AsyncIterator[dict[str, Any]]:
        await self._first_input.wait()
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item


@pytest.fixture()
def test_settings() -> Settings:
    """Isolated settings for offline tests."""
    return Settings(
        gemini_api_key="",
        rspm_mode="simulator",
        hitl_mfa_pin_hash=hash_mfa_pin("258096"),
        hitl_token_ttl_seconds=120,
        audit_hmac_secret="test-audit-hmac-secret-32-bytes-ok",  # noqa: S106
    )


@pytest.fixture()
def container(test_settings: Settings) -> Any:
    """In-memory AppContainer with zero disk side effects."""
    c = AppContainer.build(test_settings, in_memory=True)
    yield c
    c.close()


@asynccontextmanager
async def fake_session_cm(session: FakeLiveVoiceSession) -> AsyncIterator[FakeLiveVoiceSession]:
    """Async context manager yielding a pre-configured FakeLiveVoiceSession."""
    yield session
