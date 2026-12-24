"""The web app: API, MCP server and interface in one process."""

import logging
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import api, errors, housekeeping, pages
from app.config import settings
from app.guard import LOOPBACK, Guard
from app.mcp import server
from app.runtime import Runtime
from app.services import files, memory_reader

WEB = Path(__file__).parent / "web"  # the built interface


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with app.state.runtime.running() as runtime:
        housekeeping.begin(runtime)
        memory_reader.begin(runtime)
        files.begin(runtime)
        yield


def create_app(port: int | None = None) -> FastAPI:
    """Served by `podium`, or by `uvicorn app.main:create_app --factory` when hosted."""
    logging.getLogger("httpx2").setLevel(logging.WARNING)  # it logs a line per request
    app = FastAPI(
        title="Podium",
        version=version("podium"),
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    app.state.runtime = Runtime(port or settings.podium_port)
    errors.install(app)
    app.include_router(api.router)
    server.install(app)
    pages.install(app, WEB)
    if settings.hosted:
        origins = {origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()}
        app.add_middleware(
            CORSMiddleware,
            allow_origins=sorted(origins),
            allow_methods=["*"],
            allow_headers=["Authorization", "Content-Type"],
        )
        app.add_middleware(Guard, hosts=set(settings.allowed_hosts) or None, origins=origins)
    else:
        app.add_middleware(Guard, hosts=LOOPBACK | set(settings.allowed_hosts))
    return app
