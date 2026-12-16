"""Dependency injection container wiring Hexagonal Ports to active adapters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rspm_voice_noc.adapters.crypto_vault import LocalCryptoVaultAdapter
from rspm_voice_noc.adapters.smdp_simulator import SimulatorSmdpAdapter
from rspm_voice_noc.adapters.tca_engine import TcaTemplateEngine
from rspm_voice_noc.config import Settings
from rspm_voice_noc.security.certin_audit import CertInHashChainAuditLogger
from rspm_voice_noc.security.hitl_policy import HitlPolicyEngine
from rspm_voice_noc.security.redactor import RedactionGateway


@dataclass(frozen=True)
class AppContainer:
    """Holds application services and port implementations."""

    settings: Settings
    smdp: SimulatorSmdpAdapter
    tca: TcaTemplateEngine
    crypto: LocalCryptoVaultAdapter
    audit: CertInHashChainAuditLogger
    redactor: RedactionGateway
    hitl: HitlPolicyEngine

    @classmethod
    def build(cls, settings: Settings, in_memory: bool = False) -> AppContainer:
        """Construct wired adapters according to RSPM_MODE and settings."""
        if settings.rspm_mode != "simulator":
            raise NotImplementedError(
                f"RSPM_MODE={settings.rspm_mode!r} requires production SM-DP+/PKCS#11 adapters."
            )

        if in_memory:
            smdp_db: Path | str = ":memory:"
            audit_db: Path | str = ":memory:"
        else:
            settings.data_dir.mkdir(parents=True, exist_ok=True)
            smdp_db = settings.data_dir / "smdp_sim.sqlite"
            audit_db = settings.data_dir / "certin_audit.sqlite"

        return cls(
            settings=settings,
            smdp=SimulatorSmdpAdapter(
                smdp_db,
                cache_ttl_seconds=settings.log_cache_ttl_seconds,
            ),
            tca=TcaTemplateEngine(db_path=smdp_db),
            crypto=LocalCryptoVaultAdapter(),
            audit=CertInHashChainAuditLogger(audit_db),
            redactor=RedactionGateway(hmac_secret=settings.audit_hmac_secret),
            hitl=HitlPolicyEngine(
                expected_pin_hash=settings.resolved_mfa_pin_hash(),
                token_ttl_seconds=settings.hitl_token_ttl_seconds,
            ),
        )

    def close(self) -> None:
        """Release underlying database resources."""
        self.smdp.close()
        self.tca.close()
        self.audit.close()
