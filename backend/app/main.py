"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.api import auth_routes, evidence, incidents, investigations, workspaces
from app.api.incidents import purge_expired
from app.controller.investigation import fail_interrupted
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.middleware import RequestContextMiddleware
from app.database.session import get_engine, get_sessionmaker


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # Background investigations run in this process; any left unfinished by a restart can never
    # finish, so they are marked failed instead of appearing to run forever.
    try:
        with get_sessionmaker()() as db:
            fail_interrupted(db)
            purge_expired(db)  # the dashboard promises deletion at expires_at
    except SQLAlchemyError:  # schema not migrated yet: /ready reports the database problem
        logging.getLogger("failtrace").warning("could not check for interrupted or expired investigations")
    yield


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    app = FastAPI(
        title="FailTrace API",
        version=__version__,
        docs_url="/docs" if settings.env != "production" else None,
        redoc_url=None,
        lifespan=_lifespan,
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "PATCH"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    install_error_handlers(app)

    for router in (auth_routes.router, workspaces.router, incidents.router, investigations.router, evidence.router):
        app.include_router(router, prefix="/api/v1")

    @app.get("/health", tags=["ops"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/ready", tags=["ops"])
    def ready() -> dict[str, str]:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ready", "database": "ok", "inference_backend": settings.inference_backend}

    return app


app = create_app()
