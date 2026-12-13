"""Credential-free evaluation replay; opt-in local aggregate operations."""

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import ops
from app.release_policy import AUTONOMOUS_DELIVERY_ALLOWED

logger = logging.getLogger(__name__)
DASHBOARD = Path(__file__).resolve().parent / "dashboard"


def create_app(*, live_ops: bool = False) -> FastAPI:
    application = FastAPI(title="AI Customer Support | Quality & Operations")
    if live_ops:
        # Additional local-host defense; this is not authentication.
        application.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=["localhost", "127.0.0.1", "testserver"],
        )

    @application.get("/")
    def root() -> dict:
        return {
            "name": "AI customer support",
            "status": "ok",
            "dashboard": "/dashboard/",
            "health": "/health",
            "readiness": "/health/ready",
            "operations": "/ops/summary",
            "docs": "/docs",
        }

    @application.get("/portfolio/mode")
    def mode() -> dict:
        return {
            "mode": "local_operations" if live_ops else "replay",
            "autonomous_delivery_allowed": AUTONOMOUS_DELIVERY_ALLOWED,
        }

    @application.get("/health")
    @application.get("/health/live")
    def health() -> dict:
        return {"status": "ok"}

    @application.get("/health/ready")
    def readiness():
        scope = "database_and_configuration"
        if not live_ops:
            return JSONResponse(
                status_code=503,
                content={"status": "disabled", "scope": scope},
            )
        try:
            ops.verify_readiness()
        except Exception as error:  # Never return connection details.
            logger.warning("readiness_failed error_type=%s", type(error).__name__)
            return JSONResponse(
                status_code=503, content={"status": "not_ready", "scope": scope}
            )
        return {"status": "ready", "scope": scope}

    @application.get("/ops/summary")
    def summary():
        if not live_ops:
            return JSONResponse(status_code=503, content={"status": "disabled"})
        try:
            result = ops.operational_summary()
        except Exception as error:  # Never substitute zeros for unknown data.
            logger.warning("ops_summary_failed error_type=%s", type(error).__name__)
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return {"status": "ok", **result}

    application.mount(
        "/dashboard", StaticFiles(directory=DASHBOARD, html=True), name="dashboard"
    )
    return application


app = create_app(live_ops=os.getenv("PORTFOLIO_LIVE_OPS") == "1")
