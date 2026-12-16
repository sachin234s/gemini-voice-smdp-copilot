"""TCA v3.3 Interoperable Profile Package (IPP) template and sandbox diff engine."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rspm_voice_noc.adapters.cache import BoundedTtlCache
from rspm_voice_noc.domain.exceptions import NotFoundError
from rspm_voice_noc.domain.models import (
    EccCurve,
    SgpMode,
    StagedProfileDiff,
    StagedStatus,
    TcaTemplate,
)


class TcaTemplateEngine:
    """Manages TCA v3.3 base packages, regional/vendor overlays, and SQLite-backed staging."""

    def __init__(
        self,
        max_staged: int = 500,
        db_path: Path | str | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._max_staged = max(10, max_staged)
        self._db_path = str(db_path) if db_path is not None else ":memory:"
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._tpl_cache: BoundedTtlCache[list[TcaTemplate]] = BoundedTtlCache(
            maxsize=8,
            ttl_seconds=30.0,
        )
        self._templates: dict[str, TcaTemplate] = {
            "KA_5G_SA_V3": TcaTemplate(
                template_id="KA_5G_SA_V3",
                name="Karnataka 5G SA Core",
                circle="Karnataka",
                vendor="G+D",
                sgp_mode=SgpMode.SGP22_CONSUMER,
                tca_version="3.3",
                ecc_curve=EccCurve.NIST_P256,
                asn1_profile_type="ProfileElement.Header+USIM+ISIM+5GSA",
                base_package="5G SA Roaming Core",
                overlay_params={"mcc": "404", "mnc": "45", "slice_sst": "1"},
            ),
            "MH_IOT_V2": TcaTemplate(
                template_id="MH_IOT_V2",
                name="Maharashtra SGP.32 IoT Legacy",
                circle="Maharashtra",
                vendor="Vendor X",
                sgp_mode=SgpMode.SGP32_IOT,
                tca_version="3.3",
                ecc_curve=EccCurve.NIST_P256,
                asn1_profile_type="ProfileElement.Header+USIM+IoT_eIM",
                base_package="LPWA IoT Metering Core",
                overlay_params={"mcc": "404", "mnc": "20", "psm_timer": "300s"},
            ),
            "DL_LEGACY_4G_V1": TcaTemplate(
                template_id="DL_LEGACY_4G_V1",
                name="Delhi 4G Legacy Base",
                circle="Delhi",
                vendor="Vendor Y",
                sgp_mode=SgpMode.SGP22_CONSUMER,
                tca_version="3.1",
                ecc_curve=EccCurve.BRAINPOOL_P256R1,
                asn1_profile_type="ProfileElement.Header+USIM+4G_LTE_ONLY",
                base_package="4G Consumer Voice/Data",
                overlay_params={"mcc": "404", "mnc": "10", "legacy_only": "true"},
            ),
        }
        self._staged: OrderedDict[str, StagedProfileDiff] = OrderedDict()
        self._init_schema()
        self._load_persisted_state()

    def _init_schema(self) -> None:
        with self._lock:
            if self._db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
                self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tca_staged_diffs (
                    staging_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tca_custom_templates (
                    template_id TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def _load_persisted_state(self) -> None:
        with self._lock:
            tpl_rows = self._conn.execute(
                "SELECT payload_json FROM tca_custom_templates"
            ).fetchall()
            for r in tpl_rows:
                tpl = TcaTemplate.model_validate_json(str(r["payload_json"]))
                self._templates[tpl.template_id] = tpl

            staged_rows = self._conn.execute(
                "SELECT payload_json FROM tca_staged_diffs ORDER BY created_at_utc ASC"
            ).fetchall()
            for r in staged_rows[-self._max_staged :]:
                diff = StagedProfileDiff.model_validate_json(str(r["payload_json"]))
                self._staged[diff.staging_id] = diff

    def _persist_staged_locked(self, diff: StagedProfileDiff) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO tca_staged_diffs (staging_id, payload_json, created_at_utc)
            VALUES (?, ?, ?)
            """,
            (diff.staging_id, diff.model_dump_json(), diff.created_at_utc.isoformat()),
        )
        self._conn.commit()

    def close(self) -> None:
        """Close underlying SQLite persistence connection."""
        with self._lock:
            self._conn.close()

    @staticmethod
    def compute_diff_hash(
        source_template_id: str,
        target_template_id: str,
        target_circle: str,
        target_vendor: str,
        previous_curve: EccCurve,
        new_curve: EccCurve,
        asn1_changes: dict[str, Any],
    ) -> str:
        """Compute deterministic SHA-256 digest of the canonical staged ASN.1 diff."""
        canonical = json.dumps(
            {
                "source_template_id": source_template_id,
                "target_template_id": target_template_id,
                "target_circle": target_circle,
                "target_vendor": target_vendor,
                "previous_curve": previous_curve.value,
                "new_curve": new_curve.value,
                "asn1_changes": asn1_changes,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def list_templates(self) -> list[TcaTemplate]:
        """Return all registered TCA templates (backed by bounded L1 TTL cache)."""
        cached = self._tpl_cache.get("all")
        if cached is not None:
            return list(cached)
        with self._lock:
            templates = list(self._templates.values())
        self._tpl_cache.set("all", templates)
        return list(templates)

    def get_template(self, template_id: str) -> TcaTemplate:
        """Fetch template by exact ID or raise NotFoundError."""
        with self._lock:
            tpl = self._templates.get(template_id)
            if tpl is None:
                raise NotFoundError(f"TCA template {template_id!r} not found")
            return tpl

    def stage_clone_diff(
        self,
        source_template_id: str,
        target_circle: str,
        target_vendor: str,
        target_curve: EccCurve,
    ) -> StagedProfileDiff:
        """Clone a source template into sandbox with updated circle, vendor, and ECC curve."""
        src = self.get_template(source_template_id)
        slug_circle = target_circle.strip().upper()[:2]
        slug_vendor = target_vendor.strip().upper().replace(" ", "")
        target_template_id = f"{slug_circle}_5G_IOT_{slug_vendor}_V3"
        staging_id = f"stg_{uuid.uuid4().hex[:10]}"

        asn1_changes: dict[str, Any] = {
            "tcaVersion": "3.3",
            "profileHeader.eUICCMandatoryServices": ["5G_SA", "SGP32_EIM"],
            "eccKeyParameter.curve": {
                "from": src.ecc_curve.value,
                "to": target_curve.value,
            },
            "regionalOverlay.circle": {"from": src.circle, "to": target_circle},
            "vendorOverlay.euiccVendor": {"from": src.vendor, "to": target_vendor},
        }
        diff_sha256 = self.compute_diff_hash(
            source_template_id=src.template_id,
            target_template_id=target_template_id,
            target_circle=target_circle,
            target_vendor=target_vendor,
            previous_curve=src.ecc_curve,
            new_curve=target_curve,
            asn1_changes=asn1_changes,
        )
        summary = (
            f"Clone {src.template_id} -> {target_template_id} for {target_circle} / "
            f"{target_vendor}; switch ECC curve {src.ecc_curve.value} -> {target_curve.value}."
        )
        staged = StagedProfileDiff(
            staging_id=staging_id,
            source_template_id=src.template_id,
            target_template_id=target_template_id,
            target_circle=target_circle,
            target_vendor=target_vendor,
            previous_curve=src.ecc_curve,
            new_curve=target_curve,
            asn1_changes=asn1_changes,
            diff_summary=summary,
            diff_sha256=diff_sha256,
            status=StagedStatus.AWAITING_HITL_MFA,
            created_at_utc=datetime.now(UTC),
        )
        with self._lock:
            self._staged[staging_id] = staged
            self._staged.move_to_end(staging_id)
            while len(self._staged) > self._max_staged:
                evicted_id, _ = self._staged.popitem(last=False)
                self._conn.execute(
                    "DELETE FROM tca_staged_diffs WHERE staging_id = ?",
                    (evicted_id,),
                )
            self._persist_staged_locked(staged)
        return staged

    def get_staged_diff(self, staging_id: str) -> StagedProfileDiff:
        """Retrieve a staged diff or raise NotFoundError."""
        with self._lock:
            diff = self._staged.get(staging_id)
            if diff is None:
                raise NotFoundError(f"Staged profile {staging_id!r} not found")
            return diff

    def list_staged_diffs(self) -> list[StagedProfileDiff]:
        """List all staged diffs ordered newest first."""
        with self._lock:
            return sorted(
                self._staged.values(),
                key=lambda d: d.created_at_utc,
                reverse=True,
            )

    def replace_staged_diff_for_test(self, diff: StagedProfileDiff) -> None:
        """Replace staged diff record in-memory & SQLite (intended for tamper detection tests)."""
        with self._lock:
            if diff.staging_id not in self._staged:
                raise NotFoundError(f"Staged profile {diff.staging_id!r} not found")
            self._staged[diff.staging_id] = diff
            self._persist_staged_locked(diff)

    def mark_staged_released(self, staging_id: str) -> StagedProfileDiff:
        """Transition a staged diff to RELEASED and register the new template."""
        with self._lock:
            diff = self._staged.get(staging_id)
            if diff is None:
                raise NotFoundError(f"Staged profile {staging_id!r} not found")
            updated = diff.model_copy(update={"status": StagedStatus.RELEASED})
            self._staged[staging_id] = updated
            self._persist_staged_locked(updated)
            src = self._templates.get(diff.source_template_id)
            if src is not None:
                new_tpl = TcaTemplate(
                    template_id=diff.target_template_id,
                    name=f"{diff.target_circle} {diff.target_vendor} 5G IoT",
                    circle=diff.target_circle,
                    vendor=diff.target_vendor,
                    sgp_mode=SgpMode.SGP32_IOT,
                    tca_version="3.3",
                    ecc_curve=diff.new_curve,
                    asn1_profile_type="ProfileElement.Header+USIM+5GSA+SGP32_eIM",
                    base_package=src.base_package,
                    overlay_params={**src.overlay_params, "circle": diff.target_circle},
                )
                self._templates[diff.target_template_id] = new_tpl
                self._conn.execute(
                    "INSERT OR REPLACE INTO tca_custom_templates VALUES (?, ?)",
                    (new_tpl.template_id, new_tpl.model_dump_json()),
                )
                self._conn.commit()
        self._tpl_cache.invalidate_all()
        return updated
