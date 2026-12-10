"""Readiness checks and the self-contained Swagger page."""

from datetime import datetime, timezone
from html import escape
import logging
from pathlib import Path
from secrets import token_urlsafe
from shutil import disk_usage, which
from tempfile import TemporaryFile

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nodesh_api.config import Settings
from nodesh_api.database import engine
from nodesh_api.models.analysis import AnalysisRun
from nodesh_api.models.document import DocumentCleanup

SCHEMA_REVISION = "20261115_0015"
SWAGGER_CDN = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
logger = logging.getLogger("uvicorn.error.nodesh")


def report_capacity(session: Session, uploads_dir: Path) -> None:
    queued, oldest = session.execute(
        select(func.count(), func.min(AnalysisRun.created_at)).where(AnalysisRun.status == "queued")
    ).one()
    cleanup = session.scalar(select(func.count()).select_from(DocumentCleanup))
    now = datetime.now(timezone.utc)
    age = max(0, (now - oldest.replace(tzinfo=oldest.tzinfo or timezone.utc)).total_seconds()) if oldest else 0
    logger.info("capacity queued=%d oldest_queue_seconds=%.0f document_cleanup=%d uploads_free_bytes=%d",
                queued, age, cleanup, disk_usage(uploads_dir).free)


def ready(settings: Settings) -> bool:
    if settings.require_ocr and not (which("tesseract") and which("pdftoppm")):
        return False
    try:
        with engine.connect() as connection:
            if connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all() != [SCHEMA_REVISION]:
                return False
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryFile(dir=settings.uploads_dir):
            pass
    except (OSError, SQLAlchemyError):
        return False
    return True


def add_operations(app: FastAPI, settings: Settings) -> None:
    @app.get("/readyz", include_in_schema=False)
    def readiness() -> Response:
        healthy = ready(settings)
        return JSONResponse({"status": "ready" if healthy else "unavailable"}, status_code=200 if healthy else 503)

    if not settings.enable_api_docs:
        return

    if settings.swagger_assets is not None:
        @app.get("/docs/assets/{name}", include_in_schema=False)
        def swagger_asset(name: str) -> Response:
            if name not in {"swagger-ui-bundle.js", "swagger-ui.css"}:
                return Response(status_code=404)
            path: Path = settings.swagger_assets / name
            if not path.is_file():
                return Response(status_code=404)
            return FileResponse(path)

    @app.get("/docs", include_in_schema=False)
    def docs(request: Request) -> Response:
        nonce = token_urlsafe()
        prefix = request.scope.get("root_path", "").rstrip("/")
        local = settings.swagger_assets is not None
        assets = f"{prefix}/docs/assets" if local else SWAGGER_CDN
        script, style = (escape(f"{assets}/{name}", quote=True) for name in ("swagger-ui-bundle.js", "swagger-ui.css"))
        schema = escape(f"{prefix}/openapi.json", quote=True)
        script_host = "" if local else f" {script}"
        style_host = "" if local else f" {style}"
        csp = (f"default-src 'self'; frame-ancestors 'none'; object-src 'none'; "
               f"script-src 'self' 'nonce-{nonce}'{script_host}; style-src 'self' 'unsafe-inline'{style_host}; img-src 'self' data:;")
        return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Nodesh API documentation</title>
<link rel="stylesheet" href="{style}"></head><body>
<div id="swagger-ui" data-schema="{schema}"></div>
<script src="{script}"></script>
<script nonce="{nonce}">
const target = document.getElementById("swagger-ui");
SwaggerUIBundle({{url: target.dataset.schema, dom_id: "#swagger-ui", validatorUrl: null}});
</script></body></html>""", headers={"Content-Security-Policy": csp})
