"""Unit & API tests for bounded caching, sliding-window rate limits, and high-volume bounds."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from rspm_voice_noc.adapters.cache import BoundedTtlCache
from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.adapters.tca_engine import TcaTemplateEngine
from rspm_voice_noc.api.main import create_app
from rspm_voice_noc.config import Settings
from rspm_voice_noc.domain.models import EccCurve, HitlTier
from rspm_voice_noc.security.certin_audit import CertInHashChainAuditLogger
from rspm_voice_noc.security.rate_limiter import SlidingWindowRateLimiter


def test_bounded_ttl_cache_evicts_lru_and_expires() -> None:
    cache: BoundedTtlCache[str] = BoundedTtlCache(maxsize=2, ttl_seconds=0.05)
    cache.set("k1", "v1")
    cache.set("k2", "v2")
    assert cache.get("k1") == "v1"  # promotes k1, so k2 is LRU
    cache.set("k3", "v3")
    assert cache.get("k2") is None
    assert cache.get("k1") == "v1"
    assert cache.get("k3") == "v3"

    time.sleep(0.06)
    assert cache.get("k1") is None


def test_rate_limiter_enforces_bucket_and_api_returns_429() -> None:
    limiter = SlidingWindowRateLimiter(max_clients=32, window_seconds=60.0)
    assert limiter.check("10.0.0.1", "write_mfa", limit=2).allowed is True
    assert limiter.check("10.0.0.1", "write_mfa", limit=2).allowed is True
    denied = limiter.check("10.0.0.1", "write_mfa", limit=2)
    assert denied.allowed is False
    assert denied.retry_after_seconds >= 1

    settings = Settings(
        rspm_mode="simulator",
        rate_limit_read_per_min=5,
        rate_limit_write_per_min=2,
    )
    container = AppContainer.build(settings, in_memory=True)
    app = create_app(settings=settings, container=container)
    client = TestClient(app)

    # Read bucket allows 5 requests, 6th returns 429 with Retry-After.
    for _ in range(5):
        assert client.get("/api/templates").status_code == 200
    over_read = client.get("/api/templates")
    assert over_read.status_code == 429
    assert int(over_read.headers["Retry-After"]) >= 1

    # Write bucket is independent and tighter (2 requests, 3rd returns 429).
    payload = {
        "source_template_id": "KA_5G_SA_V3",
        "target_circle": "Maharashtra",
        "target_vendor": "Vendor X",
        "target_curve": EccCurve.BRAINPOOL_P256R1.value,
    }
    assert client.post("/api/staged", json=payload).status_code == 200
    assert client.post("/api/staged", json=payload).status_code == 200
    over_write = client.post("/api/staged", json=payload)
    assert over_write.status_code == 429

    # Excessive query pagination limit must be rejected cleanly with 422 on a fresh client IP.
    bad_limit = client.get(
        "/api/logs?limit=5000",
        headers={"X-Forwarded-For": "10.0.0.99"},
    )
    assert bad_limit.status_code == 422
    container.close()


def test_bounded_staged_store_and_streaming_audit_verification() -> None:
    tca = TcaTemplateEngine(max_staged=10)
    for idx in range(15):
        tca.stage_clone_diff(
            "KA_5G_SA_V3",
            f"Circle{idx}",
            "Vendor X",
            EccCurve.BRAINPOOL_P256R1,
        )
    assert len(tca.list_staged_diffs()) == 10

    audit = CertInHashChainAuditLogger(":memory:")
    for idx in range(7):
        audit.append(
            f"corr_{idx}",
            "tester",
            HitlTier.TIER1_AUTO_READ,
            "query",
            "SUCCESS",
            {"idx": idx},
        )
    assert audit.count_records() == 7
    assert audit.verify_chain(batch_size=2) is True
    audit.close()
