import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from nodesh_api.config import get_settings
from nodesh_api.database import SessionLocal
from nodesh_api.operations import add_operations, report_capacity
from nodesh_api.routers.analyze import router as analyze_router
from nodesh_api.routers.comparison import router as comparison_router
from nodesh_api.routers.concepts import router as concepts_router
from nodesh_api.routers.documents import router as documents_router
from nodesh_api.routers.graph import router as graph_router
from nodesh_api.routers.portability import router as portability_router
from nodesh_api.routers.relationships import router as relationships_router
from nodesh_api.routers.search import router as search_router
from nodesh_api.routers.workspaces import router as workspaces_router
from nodesh_api.services.analysis_queue import Claim, claim_next_run, renew_claim
from nodesh_api.services.background_analysis import execute_analysis
from nodesh_api.services.document_cleanup import sweep_pending_files
from nodesh_api.services.workspaces import purge_expired_workspaces
from nodesh_api.storage import get_uploads_directory


logger = logging.getLogger("uvicorn.error.nodesh")


def sweep_expired_workspaces() -> None:
    with SessionLocal() as session:
        uploads_directory = get_uploads_directory()
        purge_expired_workspaces(session, uploads_directory)
        sweep_pending_files(session, uploads_directory)
        if get_settings().production:
            report_capacity(session, uploads_directory)


def claim_work() -> Claim | None:
    with SessionLocal() as session:
        return claim_next_run(session)


def renew_work(claim: Claim) -> None:
    with SessionLocal() as session:
        renew_claim(session, claim)


async def analysis_worker_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            claim = await run_in_threadpool(claim_work)
            if claim is not None:
                started = time.monotonic()
                work = asyncio.create_task(run_in_threadpool(execute_analysis, claim, SessionLocal, get_uploads_directory()))
                while not work.done():
                    await asyncio.wait({work}, timeout=20)
                    if not work.done():
                        try:
                            await run_in_threadpool(renew_work, claim)
                        except Exception:
                            logger.error("Could not renew the analysis lease")
                await work
                if get_settings().production:
                    logger.info("analysis_attempt attempt=%d elapsed_ms=%.0f", claim.attempts,
                                (time.monotonic() - started) * 1000)
                continue
        except Exception:
            logger.exception("Could not process the analysis queue")
        try:
            await asyncio.wait_for(stop.wait(), timeout=1)
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop = asyncio.Event()

    async def sweep_periodically() -> None:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=60)
            except TimeoutError:
                try:
                    await run_in_threadpool(sweep_expired_workspaces)
                except Exception:
                    logger.exception("Could not scan for expired workspaces")

    task = asyncio.create_task(sweep_periodically())
    worker = asyncio.create_task(analysis_worker_loop(stop))
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(task, worker)


settings = get_settings()
app = FastAPI(title="Nodesh API", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None)
add_operations(app, settings)
allowed_origins = [o.strip() for o in settings.web_origin.split(",") if o.strip()]
app.include_router(workspaces_router)
app.include_router(documents_router)
app.include_router(concepts_router)
app.include_router(relationships_router)
app.include_router(graph_router)
app.include_router(analyze_router)
app.include_router(search_router)
app.include_router(comparison_router)
app.include_router(portability_router)

# In-memory sliding window rate limiting
_request_history: dict[str, list[float]] = defaultdict(list)
_upload_history: dict[str, list[float]] = defaultdict(list)
_analyze_history: dict[str, list[float]] = defaultdict(list)
_last_rate_limit_prune = 0.0
MAX_CLIENT_BUCKETS = 10000


def prune_rate_limits(now: float) -> None:
    global _last_rate_limit_prune
    if now - _last_rate_limit_prune >= 60:
        cutoff = now - 60
        for history in (_request_history, _upload_history, _analyze_history):
            expired = [key for key, hits in history.items() if not hits or hits[-1] <= cutoff]
            for key in expired:
                del history[key]
        _last_rate_limit_prune = now


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    path = request.url.path.rstrip("/")
    method = request.method
    archive_import = method == "POST" and path == "/api/v1/workspace-import"
    # Archive imports enforce their own size limit while streaming the request.
    content_length = request.headers.get("content-length")
    content_type = request.headers.get("content-type", "")
    if not archive_import and content_length and "multipart/form-data" not in content_type:
        try:
            if int(content_length) > 1024 * 1024:
                return JSONResponse(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    content={"detail": "Request body exceeds maximum allowed size of 1MB"},
                )
        except ValueError:
            pass

    # 2. Sliding window rate limiter
    client_ip = request.client.host if request.client else "127.0.0.1"
    now = time.monotonic()
    prune_rate_limits(now)
    if client_ip not in _request_history and len(_request_history) >= MAX_CLIENT_BUCKETS:
        return JSONResponse({"detail": "Request capacity reached. Try again shortly."}, status_code=429,
                            headers={"Retry-After": "60"})

    # Clean history older than 60 seconds
    cutoff = now - 60.0
    _request_history[client_ip] = [t for t in _request_history[client_ip] if t > cutoff]

    if len(_request_history[client_ip]) >= 300:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": "Rate limit exceeded. Maximum 300 requests per minute."},
            headers={"Retry-After": "60"},
        )
    _request_history[client_ip].append(now)

    # Route-specific rate limits for expensive operations
    if method == "POST" and ("/documents" in path or archive_import):
        _upload_history[client_ip] = [t for t in _upload_history[client_ip] if t > cutoff]
        if len(_upload_history[client_ip]) >= 60:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Upload rate limit exceeded. Maximum 60 uploads per minute."},
                headers={"Retry-After": "60"},
            )
        _upload_history[client_ip].append(now)

    elif method == "POST" and (
        "/analyze" in path or path == "/api/v1/workspaces/sample"
        or path.endswith(("/graph/edits", "/graph/edits/undo", "/archive", "/shares"))
    ):
        _analyze_history[client_ip] = [t for t in _analyze_history[client_ip] if t > cutoff]
        if len(_analyze_history[client_ip]) >= 40:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Rate limit exceeded for analysis and graph edits. Try again in a minute."},
                headers={"Retry-After": "60"},
            )
        _analyze_history[client_ip].append(now)

    # Execute request
    request_id = uuid4().hex
    start = time.monotonic()
    try:
        response = await call_next(request)
    except Exception:
        logger.error("request_failed id=%s method=%s", request_id, method)
        raise
    response.headers["X-Request-ID"] = request_id
    if settings.production:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        logger.info("request id=%s method=%s route=%s status=%d elapsed_ms=%.0f", request_id, method, route,
                    response.status_code, (time.monotonic() - start) * 1000)

    # 3. Security headers
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-site")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; frame-ancestors 'none'; object-src 'none';",
    )
    return response


@app.get("/health", tags=["system"])
@app.get("/healthz", tags=["system"])
def health_check() -> dict[str, str]:
    """Return process health without requiring external dependencies."""
    return {"status": "ok", "service": "nodesh-api"}


app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
    expose_headers=["Retry-After", "X-Request-ID"],
)
