"""FastAPI application factory with security headers and static frontend mount."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from rspm_voice_noc.adapters.container import AppContainer
from rspm_voice_noc.api.routes import router
from rspm_voice_noc.config import Settings, get_settings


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

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins_list(),
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    app.include_router(router)

    frontend_dir = Path(__file__).resolve().parents[3] / "frontend"
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = create_app()
