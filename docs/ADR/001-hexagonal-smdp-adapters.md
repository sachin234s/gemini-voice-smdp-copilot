# ADR-001: Hexagonal Ports & Adapters for SM-DP+ and HSM Isolation

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
No live GSMA SGP.22/SGP.32 SM-DP+ or hardware PKCS#11 HSM is currently running in this environment, yet the prototype must behave authentically today and integrate cleanly with a production Java 21 / WildFly SM-DP+ and Cloud KMS/HSM later.

## Decision
Define strict `typing.Protocol` interfaces (`SmdpProvisioningPort`, `TcaTemplatePort`, `CryptoVaultPort`, `AuditLogPort`) in `src/rspm_voice_noc/ports/interfaces.py`. Wire concrete adapters in `src/rspm_voice_noc/adapters/container.py` controlled by `RSPM_MODE`.

## Consequences
- Zero vendor/transport coupling in the Voice Agent or Policy Engine.
- Same contract tests validate the local simulator today and real mTLS/PKCS#11 adapters later.
