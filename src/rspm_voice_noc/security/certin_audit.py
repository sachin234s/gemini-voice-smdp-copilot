"""CERT-In (2022) compliant tamper-evident SHA-256 hash-chained audit logger."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from rspm_voice_noc.domain.models import CertInAuditRecord, HitlTier

IST_TZ = timezone(timedelta(hours=5, minutes=30))
GENESIS_HASH = "0" * 64


class CertInHashChainAuditLogger:
    """Append-only SQLite audit log implementing SHA-256 chain integrity and UTC+IST timestamps."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS certin_audit_log (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    timestamp_utc TEXT NOT NULL,
                    timestamp_ist TEXT NOT NULL,
                    correlation_id TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    action TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    entry_hash TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_certin_corr
                ON certin_audit_log (correlation_id, seq DESC)
                """
            )
            self._conn.commit()

    @staticmethod
    def _compute_hash(
        prev_hash: str,
        event_id: str,
        timestamp_utc: str,
        correlation_id: str,
        actor: str,
        tier: str,
        action: str,
        outcome: str,
        details_json: str,
    ) -> str:
        canonical = json.dumps(
            {
                "prev_hash": prev_hash,
                "event_id": event_id,
                "timestamp_utc": timestamp_utc,
                "correlation_id": correlation_id,
                "actor": actor,
                "tier": tier,
                "action": action,
                "outcome": outcome,
                "details": json.loads(details_json),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def append(
        self,
        correlation_id: str,
        actor: str,
        tier: HitlTier,
        action: str,
        outcome: str,
        details: dict[str, Any],
    ) -> CertInAuditRecord:
        """Append a new hash-chained audit record."""
        now_utc = datetime.now(UTC)
        ts_utc = now_utc.isoformat()
        ts_ist = now_utc.astimezone(IST_TZ).isoformat()
        event_id = f"evt_{uuid.uuid4().hex[:12]}"
        details_json = json.dumps(details, sort_keys=True, separators=(",", ":"), default=str)

        with self._lock:
            row = self._conn.execute(
                "SELECT entry_hash FROM certin_audit_log ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            prev_hash = str(row["entry_hash"]) if row is not None else GENESIS_HASH
            entry_hash = self._compute_hash(
                prev_hash=prev_hash,
                event_id=event_id,
                timestamp_utc=ts_utc,
                correlation_id=correlation_id,
                actor=actor,
                tier=tier.value,
                action=action,
                outcome=outcome,
                details_json=details_json,
            )
            cur = self._conn.execute(
                """
                INSERT INTO certin_audit_log (
                    event_id, timestamp_utc, timestamp_ist, correlation_id,
                    actor, tier, action, outcome, details_json, prev_hash, entry_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    ts_utc,
                    ts_ist,
                    correlation_id,
                    actor,
                    tier.value,
                    action,
                    outcome,
                    details_json,
                    prev_hash,
                    entry_hash,
                ),
            )
            self._conn.commit()
            seq = int(cur.lastrowid or 0)

        return CertInAuditRecord(
            seq=seq,
            event_id=event_id,
            timestamp_utc=ts_utc,
            timestamp_ist=ts_ist,
            correlation_id=correlation_id,
            actor=actor,
            tier=tier,
            action=action,
            outcome=outcome,
            details=json.loads(details_json),
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )

    def list_records(self, limit: int = 100) -> list[CertInAuditRecord]:
        """Return recent audit records in chronological order (bounded to <= 200)."""
        bounded_limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM certin_audit_log ORDER BY seq DESC LIMIT ?
                ) ORDER BY seq ASC
                """,
                (bounded_limit,),
            ).fetchall()
        return [
            CertInAuditRecord(
                seq=int(r["seq"]),
                event_id=str(r["event_id"]),
                timestamp_utc=str(r["timestamp_utc"]),
                timestamp_ist=str(r["timestamp_ist"]),
                correlation_id=str(r["correlation_id"]),
                actor=str(r["actor"]),
                tier=HitlTier(str(r["tier"])),
                action=str(r["action"]),
                outcome=str(r["outcome"]),
                details=json.loads(str(r["details_json"])),
                prev_hash=str(r["prev_hash"]),
                entry_hash=str(r["entry_hash"]),
            )
            for r in rows
        ]

    def count_records(self) -> int:
        """Return total number of audit records stored in the chain."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM certin_audit_log").fetchone()
            return int(row["cnt"]) if row is not None else 0

    def verify_chain(self, batch_size: int = 500) -> bool:
        """Stream records in batches to verify prev_hash linkage & SHA-256 digests in O(1) RAM."""
        expected_prev = GENESIS_HASH
        with self._lock:
            cur = self._conn.execute("SELECT * FROM certin_audit_log ORDER BY seq ASC")
            while True:
                rows = cur.fetchmany(batch_size)
                if not rows:
                    break
                for r in rows:
                    if str(r["prev_hash"]) != expected_prev:
                        return False
                    recomputed = self._compute_hash(
                        prev_hash=expected_prev,
                        event_id=str(r["event_id"]),
                        timestamp_utc=str(r["timestamp_utc"]),
                        correlation_id=str(r["correlation_id"]),
                        actor=str(r["actor"]),
                        tier=str(r["tier"]),
                        action=str(r["action"]),
                        outcome=str(r["outcome"]),
                        details_json=str(r["details_json"]),
                    )
                    if recomputed != str(r["entry_hash"]):
                        return False
                    expected_prev = str(r["entry_hash"])
        return True

    def close(self) -> None:
        """Close underlying SQLite connection."""
        with self._lock:
            self._conn.close()
