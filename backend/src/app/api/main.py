"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.api.body_limit import MAX_REQUEST_BODY_BYTES, RequestBodyLimitMiddleware
from app.api.monitoring import configure_monitoring, install_probe_access_log_filter
from app.api.routes_auth import router as auth_router
from app.api.routes_elo import router as elo_router
from app.api.routes_health import router as health_router
from app.api.routes_leagues import router as leagues_router
from app.api.routes_predictions import router as predictions_router
from app.api.routes_standings import router as standings_router
from app.api.routes_trades import router as trades_router
from app.api.schemas_auth import validation_exception_handler
from app.config import DEFAULT_SECRET_KEY, get_settings
from app.projection_refresh import start_projection_scheduler


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Start the optional in-process projection scheduler and stop it on shutdown."""
    install_probe_access_log_filter()
    scheduler = start_projection_scheduler(get_settings())
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)


def create_app() -> FastAPI:
    """Build and configure the FastAPI application.

    Reads settings at call time so tests can override the environment, and adds CORS for the
    configured origins (a comma-separated `CORS_ORIGINS` value).
    """
    settings = get_settings()
    if settings.env.strip().lower() not in {"local", "test"} and (
        settings.secret_key == DEFAULT_SECRET_KEY or not settings.secret_key.strip()
    ):
        raise RuntimeError(
            "SECRET_KEY must be changed from its insecure default when ENV is not 'local' or 'test'"
        )
    app = FastAPI(title="Victory Points API", version="0.0.0", lifespan=_lifespan)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    # Added before CORS so CORS remains the outermost middleware and decorates a 413 too.
    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin for origin in settings.cors_origins.split(",") if origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(leagues_router)
    app.include_router(standings_router)
    app.include_router(predictions_router)
    app.include_router(elo_router)
    app.include_router(trades_router)
    # Installed last so its middleware is outermost and observes the full request, including
    # CORS and body-limit responses. `/metrics` stays out of the OpenAPI schema.
    configure_monitoring(app, version=app.version, environment=settings.env)
    return app


app = create_app()
