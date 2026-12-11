"""Finova AI — Backend Application Entrypoint & Lifecycle Management.

FastAPI application providing health diagnostics, financial intelligence APIs,
resilient CORS configuration, and multi-agent research coordination.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.api.middleware import RateLimitMiddleware, RequestBodyLimitMiddleware
from backend.api.routes import router as api_router
from backend.data.sec_client import is_placeholder_user_agent
from backend.data.storage import Database, DatabaseCorruptionError, DatabaseLockError
from backend.retrieval.bm25_search import BM25Index, FinancialTokenizer
from backend.retrieval.vector_store import get_vector_store
from backend.utils.logger import get_logger, setup_logging
from config.settings import (
    Settings,
    StartupConfigurationError,
    get_settings,
    validate_startup_configuration,
)

logger = get_logger("main")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application startup, configuration/integrity validation, and graceful shutdown."""
    t0 = time.perf_counter()
    settings: Settings = getattr(app.state, "settings", None) or get_settings()
    setup_logging(log_level=settings.LOG_LEVEL, log_file_path=settings.LOG_FILE_PATH)

    logger.info("=" * 60)
    logger.info(
        "Starting %s v%s in [%s] mode",
        settings.APP_NAME,
        settings.APP_VERSION,
        settings.APP_ENV,
    )
    logger.info("Host Binding: http://%s:%s", settings.HOST, settings.PORT)
    logger.info("=" * 60)

    # 1. Pre-Startup Configuration & Runtime Directory Validation (fail-closed)
    try:
        config_audit = validate_startup_configuration(settings, strict_production=True)
        for cfg_warn in config_audit.get("warnings", []):
            logger.warning("[CONFIG WARN] %s", cfg_warn)
    except StartupConfigurationError as exc:
        logger.critical("[STARTUP ABORTED] Configuration validation failed: %s", exc)
        raise

    # 2. Database Startup & Integrity Check (fail-closed, never deletes DB)
    try:
        db = Database(settings=settings)
        db_integrity = db.check_integrity()
        if not db_integrity["ok"]:
            raise RuntimeError(
                f"SQLite schema/integrity check failed: {db_integrity.get('error')}. "
                "Do not auto-delete database; inspect or restore from backup."
            )
        logger.info(
            "[INIT] Database verified successfully (SQLite WAL mode: %s, tables: %d, schema_v%s)",
            settings.DATABASE_WAL_MODE,
            db_integrity["tables_count"],
            db_integrity["schema_version"],
        )
    except Exception as exc:
        logger.critical("[STARTUP ABORTED] Database initialization/check failed: %s", exc)
        raise

    # 3. Non-destructive Vector & BM25 Index Integrity Checks
    dense_integrity: dict = {"status": "unknown", "valid": False}
    bm25_integrity: dict = {"status": "unknown", "valid": False}
    try:
        vstore = get_vector_store(
            backend=settings.EMBEDDING_BACKEND,
            dimension=settings.EMBEDDING_DIMENSION,
            index_dir=settings.resolve_path(settings.EMBEDDING_INDEX_DIR),
            model_name=settings.EMBEDDING_MODEL_NAME,
        )
        dense_integrity = vstore.validate_index_integrity(
            expected_model_name=settings.EMBEDDING_MODEL_NAME
        )
        if not dense_integrity["valid"]:
            logger.error(
                "[INDEX WARN] Dense vector index integrity issue (%s): %s. "
                "Existing index files preserved; trigger explicit rebuild to recover.",
                dense_integrity["status"],
                "; ".join(dense_integrity.get("issues", [])),
            )
        else:
            logger.info(
                "[INIT] Dense vector index check: status=%s, vectors=%d, backend=%s",
                dense_integrity["status"],
                dense_integrity["total_vectors"],
                dense_integrity["backend"],
            )
    except Exception as exc:
        dense_integrity = {"status": "error", "valid": False, "issues": [str(exc)]}
        logger.error("[INDEX WARN] Dense vector index check failed: %s", exc)

    try:
        bm25_idx = BM25Index(
            index_dir=settings.resolve_path(settings.BM25_INDEX_DIR),
            tokenizer=FinancialTokenizer(version=settings.BM25_TOKENIZER_VERSION),
            k1=settings.BM25_K1,
            b=settings.BM25_B,
        )
        bm25_integrity = bm25_idx.validate_index_integrity()
        if not bm25_integrity["valid"]:
            logger.error(
                "[INDEX WARN] BM25 index integrity issue (%s): %s. "
                "Existing index files preserved; trigger explicit rebuild to recover.",
                bm25_integrity["status"],
                "; ".join(bm25_integrity.get("issues", [])),
            )
        else:
            logger.info(
                "[INIT] BM25 sparse index check: status=%s, chunks=%d",
                bm25_integrity["status"],
                bm25_integrity["total_chunks"],
            )
    except Exception as exc:
        bm25_integrity = {"status": "error", "valid": False, "issues": [str(exc)]}
        logger.error("[INDEX WARN] BM25 index check failed: %s", exc)

    # 4. SEC User-Agent Configuration Check
    if not settings.SEC_USER_AGENT or not settings.SEC_USER_AGENT.strip():
        logger.warning(
            "[CONFIG WARN] SEC_USER_AGENT is not configured. Live SEC EDGAR requests will be unavailable."
        )
    elif is_placeholder_user_agent(settings.SEC_USER_AGENT):
        logger.warning(
            "[CONFIG WARN] SEC_USER_AGENT contains an unconfigured placeholder identity. Set genuine contact in .env."
        )
    else:
        logger.info(
            "[INIT] SEC User-Agent verified: %s", settings.mask_sec_user_agent()
        )

    # 5. Optional Service Diagnostics
    if str(settings.LLM_PROVIDER).strip().lower() in ("disabled", "none", "unavailable"):
        logger.info(
            "[INIT] LLM Provider configured: '%s' (generative synthesis disabled; deterministic workflows active)",
            settings.LLM_PROVIDER,
        )
    else:
        logger.info(
            "[INIT] LLM Provider configured: '%s' (model: %s, base_url: %s)",
            settings.LLM_PROVIDER,
            settings.OLLAMA_MODEL,
            settings.OLLAMA_BASE_URL,
        )
    logger.info(
        "[INIT] Vector Index Backend: '%s' (embedding model: %s)",
        settings.EMBEDDING_BACKEND,
        settings.EMBEDDING_MODEL_NAME,
    )

    # 6. Production Security Checks
    prod_warnings = settings.validate_production_readiness()
    for warn in prod_warnings:
        logger.warning("[SECURITY AUDIT] %s", warn)

    startup_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    app.state.startup_diagnostics = {
        "startup_time_ms": startup_ms,
        "config_valid": True,
        "config_warnings": config_audit.get("warnings", []),
        "database_integrity": db_integrity,
        "dense_index_integrity": dense_integrity,
        "bm25_index_integrity": bm25_integrity,
    }
    logger.info("[INIT] Startup validation completed in %.2f ms", startup_ms)

    yield

    logger.info("Shutting down %s cleanly...", settings.APP_NAME)


def create_application(custom_settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance.

    Args:
        custom_settings: Optional Settings override for testing or custom configuration.

    Returns:
        FastAPI: Configured application ready for serving requests.
    """
    settings = custom_settings or get_settings()

    docs_url = "/docs" if settings.DOCS_ENABLED else None
    redoc_url = "/redoc" if settings.DOCS_ENABLED else None
    openapi_url = "/openapi.json" if settings.DOCS_ENABLED else None

    app = FastAPI(
        title=settings.APP_NAME,
        description=(
            "Finova AI is a multi-agent financial research and intelligence system "
            "designed to retrieve, analyze, verify, and report on corporate financial "
            "filings and quantitative metrics with evidence-backed citations."
        ),
        version=settings.APP_VERSION,
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = settings

    # -------------------------------------------------------------------------
    # CORS Configuration
    # -------------------------------------------------------------------------
    cors_origins = settings.get_cors_origins()
    allow_credentials = settings.CORS_ALLOW_CREDENTIALS

    # Security rule: Never allow wildcard '*' with credentials=True
    if "*" in cors_origins and allow_credentials:
        logger.warning(
            "CORS wildcard origin '*' detected with allow_credentials=True. "
            "Enforcing allow_credentials=False for security compliance."
        )
        allow_credentials = False

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=allow_credentials,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=["*"],
        max_age=600,
    )

    # -------------------------------------------------------------------------
    # Request Payload Size & Public Rate-Limit Enforcement (ASGI Layer)
    # -------------------------------------------------------------------------
    if getattr(settings, "RATE_LIMIT_ENABLED", True):
        app.add_middleware(
            RateLimitMiddleware,
            requests_per_minute=getattr(settings, "RATE_LIMIT_REQUESTS_PER_MINUTE", 300),
        )
    app.add_middleware(
        RequestBodyLimitMiddleware,
        max_bytes=settings.MAX_REQUEST_BODY_BYTES,
    )

    # -------------------------------------------------------------------------
    # Security Response Headers & Structured Request Lifecycle Middleware
    # -------------------------------------------------------------------------
    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next) -> Response:
        req_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        t_req = time.perf_counter()
        response: Response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t_req) * 1000.0, 2)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Request-ID"] = req_id
        if response.status_code >= 500:
            logger.error(
                "HTTP %s %s -> %d (%.1fms, req_id=%s)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                req_id,
            )
        elif response.status_code >= 400:
            logger.warning(
                "HTTP %s %s -> %d (%.1fms, req_id=%s)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                req_id,
            )
        else:
            logger.debug(
                "HTTP %s %s -> %d (%.1fms, req_id=%s)",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
                req_id,
            )
        return response

    # -------------------------------------------------------------------------
    # Centralized Exception Handling (Sanitized Responses)
    # -------------------------------------------------------------------------
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_errors = [
            {
                "loc": err.get("loc"),
                "msg": err.get("msg"),
                "type": err.get("type"),
            }
            for err in exc.errors()
        ]
        logger.warning(
            "Validation error on %s: %d issue(s)", request.url.path, len(sanitized_errors)
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
            if hasattr(status, "HTTP_422_UNPROCESSABLE_CONTENT")
            else 422,
            content={
                "error": True,
                "status_code": 422,
                "message": "Request validation failed.",
                "detail": sanitized_errors,
                "path": request.url.path,
            },
        )

    @app.exception_handler(DatabaseLockError)
    async def db_lock_exception_handler(
        request: Request, exc: DatabaseLockError
    ) -> JSONResponse:
        logger.error("Database lock error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": True,
                "status_code": 503,
                "message": "Database is temporarily busy or locked. Please retry shortly.",
                "path": request.url.path,
            },
        )

    @app.exception_handler(DatabaseCorruptionError)
    async def db_corruption_exception_handler(
        request: Request, exc: DatabaseCorruptionError
    ) -> JSONResponse:
        logger.critical("Database corruption error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": True,
                "status_code": 503,
                "message": "Database integrity error detected. Inspect server diagnostics.",
                "path": request.url.path,
            },
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(
        request: Request, exc: HTTPException
    ) -> JSONResponse:
        logger.warning(
            "HTTP %d error on %s: %s", exc.status_code, request.url.path, exc.detail
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": True,
                "status_code": exc.status_code,
                "message": exc.detail,
                "path": request.url.path,
            },
        )

    @app.exception_handler(Exception)
    async def generic_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.error(
            "Unhandled exception on %s: %s", request.url.path, exc, exc_info=True
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": True,
                "status_code": 500,
                "message": "An unexpected internal server error occurred.",
                "path": request.url.path,
            },
        )

    # -------------------------------------------------------------------------
    # Core Root & Direct Health Check Routes
    # -------------------------------------------------------------------------
    @app.get(
        "/",
        tags=["General"],
        summary="API Root Information",
        description="Returns basic system identity and links to documentation.",
    )
    def root_info() -> dict:
        return {
            "name": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "description": "Multi-Agent Financial Research and Intelligence System",
            "documentation": "/docs" if settings.DOCS_ENABLED else "disabled",
            "health_check": "/health",
            "liveness_check": "/health/live",
            "readiness_check": f"{settings.API_V1_PREFIX}/health/ready",
            "diagnostics": f"{settings.API_V1_PREFIX}/diagnostics",
            "api_v1_prefix": settings.API_V1_PREFIX,
            "status": "operational",
        }

    @app.get(
        "/health",
        tags=["Diagnostics"],
        summary="Direct Health Check",
        description="Returns application liveness status, version, and environment.",
    )
    def direct_health_check() -> dict:
        return {
            "status": "healthy",
            "app_name": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "environment": settings.APP_ENV,
        }

    @app.get(
        "/health/live",
        tags=["Diagnostics"],
        summary="Liveness Probe",
        description="Confirms the backend process is running and responsive.",
    )
    def root_liveness_probe() -> dict:
        return {
            "status": "alive",
            "app_name": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "environment": settings.APP_ENV,
        }

    # Mount versioned API routes
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    return app


app = create_application()

if __name__ == "__main__":
    import uvicorn

    config = get_settings()
    uvicorn.run(
        "backend.main:app",
        host=config.HOST,
        port=config.PORT,
        reload=config.DEBUG,
    )
