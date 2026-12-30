import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError

from app.auth.entra import EntraVerifier
from app.config import Settings, get_settings
from app.connectors.runtime import Runtime
from app.db import make_engine, make_sessionmaker
from app.routes import (
    admin,
    agent,
    assistant,
    auth,
    catalog,
    connectors,
    dashboard,
    health,
    me,
    memory,
    notifications,
    sla,
    tickets,
)
from app.services.graph import GraphClient
from app.services.hub import NotificationHub
from app.services.jira import make_jira
from app.storage import make_storage
from app.worker import jobs_loop

log = logging.getLogger("devops_portal")


async def _unusable_value(request: Request, exc: DataError) -> JSONResponse:
    """Postgres refused a value from the request (a NUL character in a text, a number that is out
    of range). That's a mistake in the request, not a server error."""
    reason = str(exc.orig).splitlines()[0]
    log.warning("%s %s: refused by the database: %s", request.method, request.url.path, reason)
    return JSONResponse({"detail": "the request contains a value that can't be used"}, 422)


def create_app(settings: Settings | None = None) -> FastAPI:
    """App factory (run with `uvicorn app.main:create_app --factory`)."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Tests attach their own engine before startup; only create one if missing.
        owns_engine = not hasattr(app.state, "engine")
        if owns_engine:
            app.state.engine = make_engine(settings)
            app.state.sessionmaker = make_sessionmaker(app.state.engine)
            # live notifications need a LISTEN connection; tests run without one
            app.state.hub = NotificationHub(settings)
            await app.state.hub.start()
        # background jobs as a task in this process (several replicas are safe: they lock in
        # Postgres). Kept off the request path: a failing pass is logged, never raised.
        jobs = stop_jobs = None
        if owns_engine and settings.background_jobs == "inprocess":
            stop_jobs = asyncio.Event()
            jobs = asyncio.create_task(jobs_loop(settings, stop_jobs, app.state.runtime))
        log.info("devops-portal api starting (env=%s, auth=%s, background jobs=%s)",
                 settings.env, settings.auth_mode, settings.background_jobs)  # fmt: skip
        yield
        if jobs is not None and stop_jobs is not None:
            stop_jobs.set()
            try:
                await asyncio.wait_for(jobs, 30)
            except TimeoutError:
                log.warning("background jobs didn't stop in 30s")
        if app.state.hub is not None:
            await app.state.hub.stop()
        if app.state.graph is not None:
            await app.state.graph.aclose()
        if app.state.jira is not None:
            await app.state.jira.aclose()
        await app.state.runtime.aclose()
        if owns_engine:
            await app.state.engine.dispose()

    app = FastAPI(
        title="DevOps Portal API",
        version="0.2.0",
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.storage = make_storage(settings)
    app.state.jira = make_jira(settings)
    app.state.runtime = Runtime(settings)  # the assistant, rebuilt when connectors change
    app.state.connector_tests = {}  # type -> health check override (tests)
    app.state.hub = None
    app.state.graph = None
    if settings.auth_mode == "entra":
        app.state.entra = EntraVerifier(settings.entra_tenant_id, settings.entra_client_id)
        secret = settings.graph_client_secret.get_secret_value()
        if secret:
            app.state.graph = GraphClient(
                settings.entra_tenant_id, settings.entra_client_id, secret
            )

    app.add_exception_handler(DataError, _unusable_value)  # type: ignore[arg-type]

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    for router in (
        health.router,
        auth.router,
        me.router,
        catalog.router,
        tickets.router,
        notifications.router,
        sla.router,
        dashboard.router,
        assistant.router,
        connectors.router,
        memory.router,
        admin.router,
        agent.router,
    ):
        app.include_router(router)
    return app
