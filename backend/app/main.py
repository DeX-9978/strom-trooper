"""FastAPI application factory (TASK-044)."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.config import get_settings
from app.core.logging import setup_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    import asyncio

    from app.services.retention import retention_loop

    task = asyncio.create_task(retention_loop())
    yield
    task.cancel()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Curation Studio", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    from app.api import (
        routes_config,
        routes_datasets,
        routes_findings,
        routes_logs,
        routes_provenance,
        routes_references,
        routes_recipes,
        routes_runs,
    )

    app.include_router(routes_config.router)
    app.include_router(routes_datasets.router)
    app.include_router(routes_findings.router)
    app.include_router(routes_provenance.router)
    app.include_router(routes_references.router)
    app.include_router(routes_runs.router)
    app.include_router(routes_logs.router)
    app.include_router(routes_recipes.router)

    frontend = Path(__file__).resolve().parents[2] / "frontend"
    if frontend.exists():
        app.mount("/", StaticFiles(directory=str(frontend), html=True), name="frontend")
    return app


app = create_app()
