"""Stateful SQLite-backed GSMA SGP.22 (ES2+/ES9+) and SGP.32 (eIM) simulator."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from rspm_voice_noc.adapters.cache import BoundedTtlCache
from rspm_voice_noc.domain.models import EccCurve, EsLogEntry, SgpMode, TcaTemplate

MAX_QUERY_LOG_LIMIT = 100


class SimulatorSmdpAdapter:
    """Simulates SM-DP+ transaction logs and ES2+ release orders without a live core."""

    def __init__(self, db_path: Path | str, cache_ttl_seconds: float = 5.0) -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._log_cache: BoundedTtlCache[list[EsLogEntry]] = BoundedTtlCache(
            maxsize=128,
            ttl_seconds=cache_ttl_seconds,
        )
        self._cache_enabled = cache_ttl_seconds > 0
        self._init_schema()
        self._seed_if_empty()

    def _init_schema(self) -> None:
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS es_transaction_logs (
                    log_id TEXT PRIMARY KEY,
                    timestamp_utc TEXT NOT NULL,
                    interface TEXT NOT NULL,
                    sgp_mode TEXT NOT NULL,
                    circle TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    euicc_os_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_code TEXT,
                    error_detail TEXT NOT NULL,
                    subscriber_ref TEXT NOT NULL,
                    template_id TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_es_logs_ts
                ON es_transaction_logs (timestamp_utc DESC)
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_es_logs_filter
                ON es_transaction_logs (status, circle, vendor, timestamp_utc DESC)
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS es2_release_orders (
                    order_id TEXT PRIMARY KEY,
                    staging_id TEXT NOT NULL,
                    target_template_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def _seed_if_empty(self) -> None:
        with self._lock:
            count_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM es_transaction_logs"
            ).fetchone()
            if count_row is not None and int(count_row["cnt"]) > 0:
                return

            now = datetime.now(UTC)
            # Raw logs intentionally contain synthetic Indian PII/keys to verify RedactionGateway.
            seed_rows = [
                (
                    "es9_mh_001",
                    (now - timedelta(minutes=18)).isoformat(),
                    "ES9+",
                    SgpMode.SGP32_IOT.value,
                    "Maharashtra",
                    "Vendor X",
                    "v4.2-IoT",
                    "FAILED",
                    "8.1.1",
                    (
                        "ASN.1 DER ECC curve mismatch: eUICC OS v4.2-IoT requires "
                        "brainpoolP256r1, staged template uses secp256r1 "
                        "(IMSI=404451234567890 Ki=00112233445566778899aabbccddeeff)"
                    ),
                    "MSISDN +919820112233 / ICCID 899100012345678901",
                    "MH_IOT_V2",
                ),
                (
                    "es9_mh_002",
                    (now - timedelta(minutes=12)).isoformat(),
                    "ES9+",
                    SgpMode.SGP32_IOT.value,
                    "Maharashtra",
                    "Vendor X",
                    "v4.2-IoT",
                    "FAILED",
                    "8.1.1",
                    (
                        "GetBoundProfilePackage rejected: secp256r1 unsupported on "
                        "Vendor X eUICC; switch curve to brainpoolP256r1 "
                        "(EID=89049032001001234500000000000001)"
                    ),
                    "IMSI 404459876543210",
                    "MH_IOT_V2",
                ),
                (
                    "eim_mh_003",
                    (now - timedelta(minutes=7)).isoformat(),
                    "eIM/IPA",
                    SgpMode.SGP32_IOT.value,
                    "Maharashtra",
                    "Thales",
                    "v5.0-LPWA",
                    "SUCCESS",
                    None,
                    "Bound profile package delivered over mTLS CI root",
                    "IMSI 404450000011122",
                    "MH_THALES_5G",
                ),
                (
                    "es9_ka_004",
                    (now - timedelta(minutes=25)).isoformat(),
                    "ES9+",
                    SgpMode.SGP22_CONSUMER.value,
                    "Karnataka",
                    "G+D",
                    "v6.1-Consumer",
                    "SUCCESS",
                    None,
                    "Consumer 5G SA profile installed cleanly via LPA",
                    "MSISDN +919845098765",
                    "KA_5G_SA_V3",
                ),
            ]
            self._conn.executemany(
                """
                INSERT INTO es_transaction_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                seed_rows,
            )
            self._conn.commit()

    def add_log(self, entry: EsLogEntry) -> None:
        """Insert a transaction log entry (useful for integration tests)."""
        with self._lock:
            self._conn.execute(
                "INSERT INTO es_transaction_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry.log_id,
                    entry.timestamp_utc.isoformat(),
                    entry.interface,
                    entry.sgp_mode.value,
                    entry.circle,
                    entry.vendor,
                    entry.euicc_os_version,
                    entry.status,
                    entry.error_code,
                    entry.error_detail,
                    entry.subscriber_ref,
                    entry.template_id,
                ),
            )
            self._conn.commit()
        self._log_cache.invalidate_all()

    def query_logs(
        self,
        circle: str | None = None,
        vendor: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[EsLogEntry]:
        """Query ES2+/ES9+/eIM logs with bounded limit, cache, and case-insensitive filters."""
        bounded_limit = max(1, min(int(limit), MAX_QUERY_LOG_LIMIT))
        cache_key = (
            f"{(circle or '').strip().lower()}|{(vendor or '').strip().lower()}|"
            f"{(status or '').strip().lower()}|{bounded_limit}"
        )
        if self._cache_enabled:
            cached = self._log_cache.get(cache_key)
            if cached is not None:
                return list(cached)

        clauses: list[str] = []
        params: list[str | int] = []
        if circle:
            clauses.append("LOWER(circle) = LOWER(?)")
            params.append(circle.strip())
        if vendor:
            clauses.append("LOWER(vendor) = LOWER(?)")
            params.append(vendor.strip())
        if status:
            clauses.append("LOWER(status) = LOWER(?)")
            params.append(status.strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM es_transaction_logs {where_sql} "  # noqa: S608
            "ORDER BY timestamp_utc DESC LIMIT ?"
        )
        params.append(bounded_limit)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()

        entries = [
            EsLogEntry(
                log_id=str(r["log_id"]),
                timestamp_utc=datetime.fromisoformat(str(r["timestamp_utc"])),
                interface=str(r["interface"]),
                sgp_mode=SgpMode(str(r["sgp_mode"])),
                circle=str(r["circle"]),
                vendor=str(r["vendor"]),
                euicc_os_version=str(r["euicc_os_version"]),
                status=str(r["status"]),
                error_code=str(r["error_code"]) if r["error_code"] is not None else None,
                error_detail=str(r["error_detail"]),
                subscriber_ref=str(r["subscriber_ref"]),
                template_id=str(r["template_id"]),
            )
            for r in rows
        ]
        if self._cache_enabled:
            self._log_cache.set(cache_key, entries)
        return list(entries)

    def release_profile_order(self, staging_id: str, target_template_id: str) -> str:
        """Record a simulated ES2+ ReleaseProfile order and return its order ID."""
        order_id = f"ES2_REL_{uuid.uuid4().hex[:10].upper()}"
        with self._lock:
            self._conn.execute(
                "INSERT INTO es2_release_orders VALUES (?, ?, ?, ?, ?)",
                (
                    order_id,
                    staging_id,
                    target_template_id,
                    "RELEASED",
                    datetime.now(UTC).isoformat(),
                ),
            )
            self._conn.commit()
        return order_id

    def simulate_verification_download(self, template: TcaTemplate) -> EsLogEntry:
        """Simulate an ES9+/eIM download test against a TCA template and log the result."""
        now = datetime.now(UTC)
        mismatch = (
            template.vendor.lower() == "vendor x"
            and template.ecc_curve != EccCurve.BRAINPOOL_P256R1
        )
        entry = EsLogEntry(
            log_id=f"es9_ver_{uuid.uuid4().hex[:8]}",
            timestamp_utc=now,
            interface="ES9+" if template.sgp_mode == SgpMode.SGP22_CONSUMER else "ES9+/eIM",
            sgp_mode=template.sgp_mode,
            circle=template.circle,
            vendor=template.vendor,
            euicc_os_version="v4.2-IoT" if template.vendor.lower() == "vendor x" else "v6.1",
            status="FAILED" if mismatch else "SUCCESS",
            error_code="8.1.1" if mismatch else None,
            error_detail=(
                "Verification failed: Vendor X eUICC requires brainpoolP256r1 "
                "(IMSI=404451122334455)"
                if mismatch
                else (
                    f"Verification download succeeded with {template.ecc_curve.value} "
                    f"over GSMA CI mTLS (IMSI=404451122334455)"
                )
            ),
            subscriber_ref="MSISDN +919820998877",
            template_id=template.template_id,
        )
        self.add_log(entry)
        return entry

    def inject_incident_scenario(self, scenario: str) -> dict[str, object]:
        """Switch active simulator telemetry between realistic NOC outage scenarios."""
        now = datetime.now(UTC)
        norm = scenario.strip().lower()
        if norm == "compound_curve_cert":
            with self._lock:
                self._conn.execute("DELETE FROM es_transaction_logs")
                self._conn.commit()
            self._log_cache.invalidate_all()
            self._seed_if_empty()
            return {
                "scenario": "compound_curve_cert",
                "title": "Maharashtra Vendor X ECC Curve + Expiring Cert Compound Fault",
                "logs_seeded": 4,
            }
        if norm == "canary_nvm_regression":
            with self._lock:
                self._conn.execute("DELETE FROM es_transaction_logs")
                rows = [
                    (
                        "es9_nvm_001",
                        (now - timedelta(minutes=3)).isoformat(),
                        "ES9+/eIM",
                        SgpMode.SGP32_IOT.value,
                        "Maharashtra",
                        "Vendor X",
                        "v4.2-IoT",
                        "FAILED",
                        "8.2.4",
                        (
                            "ERR_NVM_LOW: GetBoundProfilePackage rejected — target eUICC NVM "
                            "free=18KB < required 34KB for MH_5G_HEAVY_V4; rollback recommended "
                            "(EID=89049032001001234500000000000099)"
                        ),
                        "IMSI 404459900112233",
                        "MH_5G_HEAVY_V4",
                    ),
                    (
                        "es9_nvm_002",
                        (now - timedelta(minutes=2)).isoformat(),
                        "ES9+/eIM",
                        SgpMode.SGP32_IOT.value,
                        "Maharashtra",
                        "Vendor X",
                        "v4.2-IoT",
                        "FAILED",
                        "8.2.4",
                        (
                            "ERR_NVM_LOW: Canary rollout failed applet install on v4.2-IoT; "
                            "IMSI=404459900112244 Ki=ffeeddccbbaa99887766554433221100"
                        ),
                        "MSISDN +919820776655",
                        "MH_5G_HEAVY_V4",
                    ),
                    (
                        "eim_mh_ok",
                        (now - timedelta(minutes=5)).isoformat(),
                        "eIM/IPA",
                        SgpMode.SGP32_IOT.value,
                        "Maharashtra",
                        "Thales",
                        "v5.0-LPWA",
                        "SUCCESS",
                        None,
                        "Thales LPWA canary traffic unaffected (100% healthy)",
                        "IMSI 404450000011122",
                        "MH_THALES_5G",
                    ),
                ]
                self._conn.executemany(
                    "INSERT INTO es_transaction_logs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                self._conn.commit()
            self._log_cache.invalidate_all()
            return {
                "scenario": "canary_nvm_regression",
                "title": "Maharashtra Canary Applet NVM Memory Regression (Error 8.2.4)",
                "logs_seeded": 3,
            }
        raise ValueError(f"Unknown telemetry scenario: {scenario!r}")

    def close(self) -> None:
        """Close underlying SQLite connection."""
        with self._lock:
            self._conn.close()
