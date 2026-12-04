# ADR-003: Gemini 3.8 Live Native Audio over Backend WebSocket Relay

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
Indian telecom NOC engineers speak mixed-language Hinglish/Kanglish in noisy bridges and interrupt mid-sentence. Cascaded `STT -> LLM -> TTS` adds 1.5–3s latency and loses acoustic context.

## Decision
Use `gemini-3.8-live` via `google-genai` (`16kHz` PCM input, `24kHz` PCM output) behind a FastAPI `/ws/voice` relay, enabling server VAD barge-in (`interrupted=True`), async tool calling, and keeping `GEMINI_API_KEY` strictly server-side.

## Consequences
- Sub-500ms conversational response with natural mid-sentence interruption.
- Browser never holds API credentials; all tool calls pass through backend redaction and HITL policy checks.
