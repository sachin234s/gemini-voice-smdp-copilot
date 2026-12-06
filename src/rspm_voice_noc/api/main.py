"""FastAPI application factory with security headers and static frontend mount."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.routes import router
from rspm_voice_noc.config import Settings, get_settings
from rspm_voice_noc.security.rate_limiter import SlidingWindowRateLimiter


def _add_security_headers(response: Response) -> Response:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def create_app(
    settings: Settings | None = None,
    container: AppContainer | None = None,
    live_session_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()
    resolved_container = container or AppContainer.build(resolved_settings)

    app = FastAPI(
        title="RSPM Voice NOC Co-Pilot",
        version="0.1.0",
        description="Voice-Driven Agentic Workflow Automation for GSMA SGP.22/32 & TCA",
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.state.container = resolved_container
    app.state.live_session_factory = live_session_factory
    app.state.rate_limiter = SlidingWindowRateLimiter()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins_list(),
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.middleware("http")
    async def security_and_rate_limit_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        path = request.url.path
        if path.startswith("/api/"):
            bucket = "write_mfa" if request.method != "GET" else "read"
            limit = (
                resolved_settings.rate_limit_write_per_min
                if bucket == "write_mfa"
                else resolved_settings.rate_limit_read_per_min
            )
            forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            client_key = forwarded or (request.client.host if request.client else "unknown")
            decision = app.state.rate_limiter.check(client_key, bucket=bucket, limit=limit)
            if not decision.allowed:
                denied = JSONResponse(
                    status_code=429,
                    content={
                        "detail": (
                            f"Rate limit exceeded for {bucket} traffic. "
                            f"Retry in {decision.retry_after_seconds}s."
                        ),
                        "bucket": bucket,
                    },
                    headers={
                        "Retry-After": str(decision.retry_after_seconds),
                        "X-RateLimit-Limit": str(decision.limit),
                        "X-RateLimit-Remaining": "0",
                    },
                )
                return _add_security_headers(denied)
            response = await call_next(request)
            if (
                response.status_code == 404
                and "application/json" not in response.headers.get("content-type", "")
            ):
                response = JSONResponse(status_code=404, content={"detail": "Not Found"})
            response.headers["X-RateLimit-Limit"] = str(decision.limit)
            response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
            return _add_security_headers(response)

        response = await call_next(request)
        return _add_security_headers(response)

    app.include_router(router)

    candidates = [
        Path(__file__).resolve().parents[3] / "frontend",
        Path.cwd() / "frontend",
    ]
    frontend_dir = next((p for p in candidates if p.is_dir()), None)

    @app.exception_handler(404)
    async def custom_404_handler(request: Request, exc: Any) -> Response:
        accept = request.headers.get("accept", "")
        if (
            frontend_dir is not None
            and not request.url.path.startswith("/api/")
            and "text/html" in accept
            and (frontend_dir / "404.html").is_file()
        ):
            return FileResponse(frontend_dir / "404.html", status_code=404)
        detail = getattr(exc, "detail", "Not Found")
        return JSONResponse(status_code=404, content={"detail": detail})

    if frontend_dir is not None:
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = create_app()
