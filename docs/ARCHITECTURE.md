# Architecture & Extensibility Design

## 1. Design Philosophy

The **RSPM Telecom NOC Workbench** follows **Hexagonal Architecture (Ports & Adapters)** so that:
1. **No live SM-DP+ / HSM is required** for development, demoing, or automated CI testing.
2. **Swapping in a production GSMA SGP.22/SGP.32 SM-DP+ or PKCS#11 HSM** requires only implementing an adapter class against the typed `Protocol` interfaces in `src/rspm_voice_noc/ports/interfaces.py` and changing `RSPM_MODE`.
3. **Safety policies are deterministic code**, never LLM prompt instructions alone.

```mermaid
flowchart TD
    UI["4-Tab Telecom NOC Workbench (WebAudio 16kHz Mic + 24kHz Playback + Echo Guard + Tier-3 MFA)"]
    WS["FastAPI WebSocket Relay (/ws/voice) & REST API (/api/*)"]
    LIVE["Gemini 3.8 Live Session (google-genai v1beta multi-turn + NON_BLOCKING tools)"]
    RED["Deterministic PII & Secret Redaction Gateway"]
    POL["3-Tier HITL Policy Engine & Diff-Hash Token Binding"]
    PORTS["Typed Ports (SmdpProvisioningPort, TcaTemplatePort, CryptoVaultPort, AuditLogPort)"]
    SIM["Local Simulators (SQLite SM-DP+/eIM, TCA v3.3 ASN.1, ECDSA Vault, CERT-In Audit)"]
    PROD["Future Production Adapters (Java 21 SM-DP+ mTLS, PKCS#11 HSM, BigQuery asia-south1)"]

    UI <-->|16kHz/24kHz PCM + Control JSON| WS
    WS <-->|v1beta WSS Audio + Tool Calls| LIVE
    WS --> POL
    POL --> RED
    RED --> PORTS
    PORTS --> SIM
    PORTS -.->|Swap via RSPM_MODE| PROD
```

---

## 2. Key Technical Details

### Voice Pipeline (`frontend/app.js` + `src/rspm_voice_noc/voice/`)
- **Browser Audio Isolation:** Uses separate `micCtx` (native hardware rate linearly resampled to exact `16000 Hz` Int16 mono PCM, routed through a `0`-gain node) and `playCtx` (`24000 Hz` output), plus `echoCancellation` and **Echo Guard** to prevent laptop speaker feedback loops.
- **Gemini Live Dual-Transport Session (`gemini_live.py`):** Supports both Google AI Studio (`GEMINI_API_KEY`, `api_version="v1beta"`) and **Vertex AI Enterprise ADC (`USE_VERTEXAI=true`, `VERTEXAI_PROJECT`, `VERTEXAI_LOCATION=asia-south1`, `v1beta1`)**, wrapping `session.receive()` in a multi-turn loop so post-`tool_call` spoken responses stream cleanly across turns.

### Package Layout

| Module | Responsibility |
|---|---|
| `src/rspm_voice_noc/domain/` | Immutable Pydantic v2 models (`EsLogEntry`, `TcaTemplate`, `StagedProfileDiff`, `HitlApprovalToken`, `CertInAuditRecord`) and typed exceptions. |
| `src/rspm_voice_noc/ports/` | `typing.Protocol` contracts decoupling business logic from infrastructure. |
| `src/rspm_voice_noc/security/` | Deterministic Indian PII/key redactor, 3-Tier HITL policy + bounded diff-hash MFA gate, streaming SHA-256 CERT-In audit logger (`fetchmany`), and `SlidingWindowRateLimiter`. |
| `src/rspm_voice_noc/adapters/` | `BoundedTtlCache` (`OrderedDict` L1 TTL+LRU), WAL/indexed SQLite SM-DP+ simulator, bounded TCA v3.3 template/curve engine, ECDSA (`NIST P-256` & `BrainpoolP256r1`) vault + cert rotation, and DI container. |
| `src/rspm_voice_noc/voice/` | `gemini-3.8-live` dual-transport adapter (`v1beta` / Vertex AI `v1beta1`), `NON_BLOCKING` function declarations, `AutonomousNocInvestigator` (multi-step blast-radius triage + counter-factual dry-run planner), and WebSocket relay with barge-in guards. |
| `src/rspm_voice_noc/api/` | FastAPI app factory, security headers + sliding-window rate-limit middleware (`429`), bounded REST routes (`/api/logs`, `/api/templates`, `/api/staged`, `/api/hitl/*`, `/api/smdp/verify-download`, `/api/certs/*/rotate`, `/api/audit`), and static frontend mount. |

---

## 3. Database Architecture (Current & Production Target)

### 3.1 Current Implementation (Hardened Local Simulator Mode)
Today (`RSPM_MODE=simulator`), persistence is split across **two WAL-enabled, indexed SQLite databases** under `settings.data_dir` (default `./data/`, or `:memory:` during unit tests via `AppContainer.build(in_memory=True)`) plus **bounded in-memory Python stores**:

| Store / File | Owner Class | Tables / Structures | What It Holds |
|---|---|---|---|
| `data/smdp_sim.sqlite` | `SimulatorSmdpAdapter`, `TcaTemplateEngine` | `es_transaction_logs`, `es2_release_orders`, `tca_staged_diffs`, `tca_custom_templates` | Synthetic GSMA SGP.22/32 logs (`compound_curve_cert` & `canary_nvm_regression`), `ES2+` release orders, and persisted sandbox `StagedProfileDiff` records |
| `data/certin_audit.sqlite` | `CertInHashChainAuditLogger` | `certin_audit_log` (indexed on `(correlation_id, seq DESC)`) | Append-only, UTC+IST, SHA-256 hash-chained (`prev_hash` -> `entry_hash`) CERT-In audit trail verified via `fetchmany(500)` streaming |
| Process RAM (`OrderedDict`) | `TcaTemplateEngine` | `_templates`, bounded `_staged` (`max_staged=500`) | TCA v3.3 base/cloned templates and sandbox-staged `StagedProfileDiff` records |
| Process RAM (`OrderedDict`) | `HitlPolicyEngine`, `LocalCryptoVaultAdapter` | `_tokens`, `_consumed_tokens` (`max_tokens=2000` + TTL pruning), `_keys`, `_certs` | Single-use MFA tokens (`120s` TTL), replay-prevention set, ECDSA private keys, and HSM cert metadata |

- **Implemented SQLite hardening:** `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=5000`, thread-lock serialization, and strict `limit` clamping (`<= 100` logs, `<= 200` audit records).
- **Why multi-pod cloud migration is still planned for horizontal prod:** Single-node SQLite and process-local `OrderedDict` stores serve single-instance deployments cleanly without OOM, whereas multi-pod HA across clusters requires moving shared state to PostgreSQL, BigQuery/ClickHouse, and Memorystore Redis (below).

### 3.2 Production Target Database Architecture (`asia-south1`)
See also the step-by-step cost-optimized rollout in [GCP Deployment Strategy](GCP_DEPLOYMENT_STRATEGY.md). To absorb high-volume telecom bursts (e.g., nationwide eSIM/IoT onboarding storms or firmware bug retries generating millions of ES9+/eIM failures) without OOM or lock contention:

```mermaid
flowchart LR
    API["Stateless FastAPI Pods"] --> REDIS["L2 Cache: Memorystore Redis (Hot RCA Summaries, Templates, MFA Tokens)"]
    API --> PG["OLTP: Cloud SQL PostgreSQL (Partitioned Orders, Staged Diffs, Cert Metadata)"]
    API --> BQ["OLAP Telemetry: BigQuery / ClickHouse (ES9+/eIM Raw Log Stream)"]
    API --> WORM["Compliance Archive: Cloud Audit / Partitioned Append Store (CERT-In 180-Day Chain)"]
```

1. **Telemetry & High-Volume ES9+/eIM Logs -> Time-Partitioned OLAP (`BigQuery` or `ClickHouse` / partitioned `PostgreSQL`):**
   - Partition by `DATE(timestamp_utc)` (daily/hourly) and cluster/index on `(circle, vendor, status, error_code)` so NOC RCA queries hit a narrow partition instead of scanning millions of historical rows.
   - Apply **TTL / cold storage tiering**: hot operational logs (7–30 days) for instant RCA, archived to Cloud Storage Parquet for long-term retention.
2. **Transactional State (`es2_release_orders`, `tca_templates`, `staged_diffs`, `hsm_certs`) -> `Cloud SQL PostgreSQL` (`asia-south1`) with Async Connection Pooling:**
   - Moves `_templates`, `_staged`, and `_certs` out of pod RAM into durable ACID storage with `PgBouncer` / SQLAlchemy async pool (`pool_size`, `max_overflow`, `statement_timeout`).
3. **CERT-In Audit Log -> Partitioned Append Store + Checkpointed Epochs (No Full-Table Scans):**
   - Never call `SELECT *` on the entire audit log. Anchor daily/hourly **epoch root hashes** (or Merkle checkpoints) so `verify_chain(since_seq=...)` only streams bounded batches (`fetchmany(500)`) or verifies the active epoch in $O(\text{window})$ memory, while retaining immutable 180-day compliance logs in WORM object storage (`Cloud Storage Object Lock`).

---

## 4. Cache Architecture (Current & Production Target)

### 4.1 Current Implementation (Process-Local L1 Caching + UI Ring Buffers)
Currently, the runtime uses **bounded process-local L1 caching** (no external Redis dependency required in local mode):
- **`@lru_cache(maxsize=1)` on `get_settings()`** (`src/rspm_voice_noc/config.py`): parses `.env` and hashes configuration once per process.
- **`BoundedTtlCache` (`src/rspm_voice_noc/adapters/cache.py`):**
  - `SimulatorSmdpAdapter._log_cache` (`maxsize=128`, default `5s` TTL via `log_cache_ttl_seconds`) caches filtered `query_logs()` responses and invalidates on every write (`add_log`, `simulate_verification_download`, `release_profile_order`).
  - `TcaTemplateEngine._tpl_cache` (`maxsize=8`, `30s` TTL) caches `list_templates()` and invalidates on `mark_staged_released()`.
- **`app.state.container` & `app.state.rate_limiter` singletons** (`src/rspm_voice_noc/api/main.py`): share warmed adapters and sliding-window buckets across requests.
- **Browser UI ring buffers (`frontend/app.js`):** Caps rendered DOM elements (`120` transcript messages, `100` AI tool trace cards, `50` log table rows) with no `localStorage`/`IndexedDB` PII caching.

### 4.2 Production Multi-Tier Cache Architecture

| Tier | Backing Technology | Cached Data | Eviction / Invalidation | Why It Prevents Crashes |
|---|---|---|---|---|
| **L1 (In-Process Bounded)** | `cachetools.TTLCache(maxsize=512, ttl=60)` | Immutable TCA base packages (`TcaTemplate`), cert summary, redacted static health metadata | Hard `maxsize` + short TTL | Bounds pod heap usage strictly; avoids DB hits on repeated template reads |
| **L2 (Distributed Cache)** | **Memorystore for Redis** (`asia-south1`, `allkeys-lru` / `volatile-ttl`) | 1. Single-use MFA tokens (`SET mfa:{id} ... EX 120`, consumed atomically via `GETDEL`)<br>2. Pre-aggregated RCA incident rollups per `(circle, vendor, error_code)` (`TTL 10–30s`)<br>3. Rate-limit counters per operator/IP | Strict `EX` TTL + write-through invalidation on `rotate_certificate` / `mark_staged_released` | Eliminates single-pod state affinity, stops `_consumed_tokens` memory leaks, and shields OLTP/OLAP from log-storm read floods |
| **L3 (Edge / Client)** | HTTP `ETag` / `Cache-Control` + **Bounded UI Ring Buffers** | Static frontend assets (`app.js`, `styles.css`) and capped DOM transcript/trace/log lists (`max 100–200` items) | Browser asset hash / FIFO DOM eviction | Prevents browser tab freeze/crash during heavy live log or WebSocket bursts |

---

## 5. High-Volume Resilience & Anti-Crash Guardrails ("Data Clutter Protection")

When flooded with noisy log bursts or concurrent operator sessions, the system applies **defensive bounds at every layer** so neither Python memory, SQLite, Gemini Live context, nor the browser tab crashes:

1. **Implemented Today in Codebase:**
   - **API Sliding-Window Rate Limiting (`src/rspm_voice_noc/security/rate_limiter.py`):** Separate per-client buckets for `read` (`120/min`) and `write_mfa` (`30/min`), bounded at `2048` LRU client keys, returning `429` with `Retry-After` and `X-RateLimit-*` headers.
   - **Strict Query & Tool Payload Budgets:** FastAPI `Query(ge=1, le=100)` on `/api/logs` and `Query(ge=1, le=200)` on `/api/audit`; `AgentToolDispatcher` caps Gemini-bound logs at `<= 20` rows and truncates oversized `error_detail` text at `320` chars.
   - **WebSocket Frame & Size Guardrails (`relay.py`):** Caps incoming base64 audio chunks (`262_144` chars), text messages (`2000` chars), and client frame rate (`50 msg/sec`).
   - **SQLite WAL, Composite Indexes & Streaming Audit:** WAL mode + `busy_timeout=5000` + `fetchmany(500)` streaming in `verify_chain()` + bounded `OrderedDict` eviction in `HitlPolicyEngine` and `TcaTemplateEngine`.
   - **Browser DOM Ring Buffers (`frontend/app.js`):** Prunes oldest transcript bubbles (`120`), trace cards (`100`), and log rows (`50`) plus graceful HTTP `429` error handling.
2. **Future Multi-Pod Production Additions (`asia-south1`):**
   - **Log-Storm Ingestion Rollup:** Collapse burst retries (e.g., 50k identical `8.1.1` errors) into structured counters (`count`, `first_seen`, `last_seen`, `sample_log_id`) per `(circle, vendor, template_id, error_code)` window before OLAP storage.
   - **Keyset Cursor Pagination:** Paginate telemetry via `(timestamp_utc, log_id)` instead of deep `OFFSET` scans.

---

## 6. Extending to a Real SM-DP+ / HSM Later

To integrate a real GSMA SGP.22/SGP.32 SM-DP+ server (e.g., Java 21 / WildFly) and hardware HSM:
1. Implement `SmdpProvisioningPort` in `src/rspm_voice_noc/adapters/smdp_rest.py` using `httpx.AsyncClient` configured with GSMA CI mTLS client certificates.
2. Implement `CryptoVaultPort` in `src/rspm_voice_noc/adapters/pkcs11_vault.py` wrapping `python-pkcs11` or Google Cloud KMS (`asia-south1`).
3. Swap `SimulatorSmdpAdapter` / `CertInHashChainAuditLogger` / `HitlPolicyEngine` state stores for the production PostgreSQL + BigQuery + Memorystore Redis adapters in `src/rspm_voice_noc/adapters/container.py` under `RSPM_MODE=production`.
4. Run the parameterized contract test suite (`tests/integration/test_smdp_tca_integration.py`) against the real endpoint to verify behavioral parity.
