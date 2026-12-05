from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.case_reports import router as case_reports_router
from app.api.cases import router as cases_router
from app.api.errors import register_error_handlers
from app.api.evidence import router as evidence_router
from app.api.findings import router as findings_router
from app.api.graph import router as graph_router
from app.api.health import router as health_router
from app.api.overview import router as overview_router
from app.api.readiness import router as readiness_router
from app.api.verifications import router as verification_router
from app.api.warmup import start_warm_up
from app.core.config import cors_origins
from app.core.info import SERVICE_VERSION
from app.services.demo.environment import build_demo_environment


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Warm the graph search up in the background so the first user request is not the slow one.
    start_warm_up()
    yield


def create_app() -> FastAPI:
    application = FastAPI(title="VerifiGST API", version=SERVICE_VERSION, lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    application.state.demo = build_demo_environment()
    register_error_handlers(application)
    application.include_router(health_router)
    application.include_router(readiness_router)
    application.include_router(verification_router)
    application.include_router(graph_router)
    application.include_router(findings_router)
    application.include_router(cases_router)
    application.include_router(case_reports_router)
    application.include_router(evidence_router)
    application.include_router(overview_router)
    return application


app = create_app()
