"""Application configuration using Pydantic Settings."""

from __future__ import annotations

import hashlib
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def hash_mfa_pin(pin: str, salt: str = "rspm-noc-l2-salt-v1") -> str:
    """Derive a salted PBKDF2-HMAC-SHA256 digest for an L2 MFA PIN."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        pin.encode("utf-8"),
        salt.encode("utf-8"),
        100_000,
    )
    return f"{salt}${digest.hex()}"


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = Field(default="", description="Google AI Studio Gemini API key")
    use_vertexai: bool = Field(
        default=False,
        description="Route Gemini Live through Vertex AI Enterprise ADC in asia-south1",
    )
    vertexai_project: str = Field(
        default="",
        description="GCP Project ID for Vertex AI Enterprise Live API (fallback: gcp_project)",
    )
    vertexai_location: str = Field(
        default="asia-south1",
        description="Vertex AI Live endpoint region for DPDP data residency",
    )
    gemini_live_model: str = Field(
        default="gemini-3.8-live",
        description="Gemini Live model identifier",
    )
    rspm_mode: Literal["simulator", "production"] = Field(default="simulator")
    data_dir: Path = Field(default=Path("./data"))
    gcp_region: str = Field(default="asia-south1")

    # Default demo PIN '258096' hashed at runtime if HITL_MFA_PIN_HASH is unset.
    hitl_mfa_pin_hash: str = Field(default="")
    hitl_token_ttl_seconds: int = Field(default=120, ge=15, le=600)
    audit_hmac_secret: str = Field(default_factory=lambda: secrets.token_hex(32))
    allowed_origins: str = Field(default="http://127.0.0.1:8000,http://localhost:8000")
    rate_limit_read_per_min: int = Field(default=120, ge=5, le=10000)
    rate_limit_write_per_min: int = Field(default=30, ge=2, le=5000)
    log_cache_ttl_seconds: float = Field(default=5.0, ge=0.0, le=300.0)

    def gemini_backend_name(self) -> Literal["vertexai", "developer_api"]:
        """Return active Gemini transport mode ('vertexai' or 'developer_api')."""
        return "vertexai" if self.use_vertexai else "developer_api"

    def is_gemini_configured(self) -> bool:
        """Return True when active Gemini auth credentials (Vertex AI or API key) are set."""
        if self.use_vertexai:
            return bool(self.vertexai_project.strip())
        return bool(self.gemini_api_key.strip())

    def resolved_mfa_pin_hash(self) -> str:
        """Return configured PBKDF2 PIN hash, or demo default ('258096') in simulator mode."""
        if self.hitl_mfa_pin_hash:
            return self.hitl_mfa_pin_hash
        if self.rspm_mode == "simulator":
            return hash_mfa_pin("258096")
        raise ValueError("HITL_MFA_PIN_HASH must be explicitly configured in production mode")

    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins."""
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
