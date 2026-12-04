"""Deterministic PII and cryptographic key redaction for Indian Telecom logs."""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any

from rspm_voice_noc.domain.models import EsLogEntry


class RedactionGateway:
    """Masks subscriber PII (IMSI, MSISDN, ICCID, EID) and SIM secrets (Ki, OPc).

    Complies with India DPDP Act 2023 data minimization and DoT/GSMA SAS-SM
    key isolation by ensuring raw subscriber identifiers never reach LLM contexts.
    """

    _KEY_SECRET_RE = re.compile(
        r"(?i)\b(ki|opc|k_i|op_c|secret|bearer|token)\s*[:=]\s*([A-Za-z0-9_\-\.]{8,128})"
    )
    _RAW_HEX32_SECRET_RE = re.compile(r"\b[0-9a-fA-F]{32}\b")
    _EID_RE = re.compile(r"\b89\d{30}\b")
    _ICCID_RE = re.compile(r"\b8991\d{14,16}\b")
    _IMSI_RE = re.compile(r"\b40[45]\d{12}\b")
    _MSISDN_RE = re.compile(r"(?:\+91[\-\s]?|(?<!\d)91)[6-9]\d{9}\b")

    def __init__(self, hmac_secret: str) -> None:
        self._secret_bytes = hmac_secret.encode("utf-8")

    def _tokenize(self, prefix: str, raw_value: str) -> str:
        digest = hmac.new(self._secret_bytes, raw_value.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{prefix}_TOK_{digest[:8]}"

    def scrub_text(self, text: str) -> str:
        """Deterministically mask PII and cryptographic secrets in free text."""
        scrubbed = self._KEY_SECRET_RE.sub(
            lambda m: f"{m.group(1)}=[REDACTED_SECRET]",
            text,
        )
        scrubbed = self._EID_RE.sub(lambda m: self._tokenize("EID", m.group(0)), scrubbed)
        scrubbed = self._ICCID_RE.sub(lambda m: self._tokenize("ICCID", m.group(0)), scrubbed)
        scrubbed = self._IMSI_RE.sub(lambda m: self._tokenize("IMSI", m.group(0)), scrubbed)
        scrubbed = self._MSISDN_RE.sub(lambda m: self._tokenize("MSISDN", m.group(0)), scrubbed)
        scrubbed = self._RAW_HEX32_SECRET_RE.sub("[REDACTED_32HEX]", scrubbed)
        return scrubbed

    def scrub_value(self, value: Any) -> Any:
        """Recursively scrub strings, lists, and dicts."""
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, list):
            return [self.scrub_value(item) for item in value]
        if isinstance(value, dict):
            return {k: self.scrub_value(v) for k, v in value.items()}
        return value

    def scrub_log_entry(self, entry: EsLogEntry) -> EsLogEntry:
        """Return a scrubbed copy of an ES2+/ES9+/eIM log entry safe for AI tools."""
        return entry.model_copy(
            update={
                "error_detail": self.scrub_text(entry.error_detail),
                "subscriber_ref": self.scrub_text(entry.subscriber_ref),
            }
        )
