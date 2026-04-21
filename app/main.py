from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.api.routes import build_api_router, scheduler_lifespan
from app.core.config import Settings, configure_logging, get_settings
from app.core.errors import register_exception_handlers
from app.core.metrics import register_metrics
from app.services.container import AppServices, build_app_services


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with scheduler_lifespan(app):
        yield


def create_app(
    settings: Settings | None = None,
    app_services: AppServices | None = None,
) -> FastAPI:
    configure_logging()
    settings = settings or get_settings()
    services = app_services or build_app_services(settings)

    app = FastAPI(
        title="Amnezia API",
        version="1.0.0",
        docs_url="/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.services = services
    app.state.cleanup_lock = asyncio.Lock()

    register_exception_handlers(app)
    register_metrics(app)
    app.include_router(build_api_router())
    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.bind_host,
        port=settings.bind_port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
