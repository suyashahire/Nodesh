"""Environment-backed application configuration."""

from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import find_dotenv, load_dotenv
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

load_dotenv(find_dotenv())


@dataclass(frozen=True)
class Settings:
    database_url: str
    web_origin: str
    uploads_dir: Path
    max_upload_bytes: int
    max_workspace_documents: int
    max_workspace_storage_bytes: int
    max_extracted_characters: int
    max_pdf_pages: int
    max_docx_uncompressed_bytes: int
    max_textrank_sentences: int
    max_ocr_pages: int
    ocr_timeout_seconds: int
    max_ocr_pixels: int
    production: bool
    enable_api_docs: bool
    require_ocr: bool
    swagger_assets: Path | None


@lru_cache
def get_settings() -> Settings:
    production = os.getenv("NODESH_ENV") == "production"
    assets = os.getenv("SWAGGER_ASSETS_DIR")
    settings = Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://nodesh:nodesh_dev_password@localhost:5432/nodesh",
        ),
        web_origin=os.getenv("WEB_ORIGIN", "http://localhost:3000"),
        uploads_dir=Path(os.getenv("UPLOADS_DIR", "uploads")).resolve(),
        max_upload_bytes=int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))),
        max_workspace_documents=int(os.getenv("MAX_WORKSPACE_DOCUMENTS", "25")),
        max_workspace_storage_bytes=int(
            os.getenv("MAX_WORKSPACE_STORAGE_BYTES", str(50 * 1024 * 1024))
        ),
        max_extracted_characters=int(os.getenv("MAX_EXTRACTED_CHARACTERS", "300000")),
        max_pdf_pages=int(os.getenv("MAX_PDF_PAGES", "100")),
        max_docx_uncompressed_bytes=int(
            os.getenv("MAX_DOCX_UNCOMPRESSED_BYTES", str(25 * 1024 * 1024))
        ),
        max_textrank_sentences=int(os.getenv("MAX_TEXTRANK_SENTENCES", "250")),
        max_ocr_pages=max(0, int(os.getenv("MAX_OCR_PAGES", "8"))),
        ocr_timeout_seconds=max(1, int(os.getenv("OCR_TIMEOUT_SECONDS", "45"))),
        max_ocr_pixels=max(1, int(os.getenv("MAX_OCR_PIXELS", "20000000"))),
        production=production,
        enable_api_docs=os.getenv("ENABLE_API_DOCS", "0" if production else "1") == "1",
        require_ocr=os.getenv("REQUIRE_OCR", "1" if production else "0") == "1",
        swagger_assets=Path(assets) if assets else None,
    )
    if production:
        validate_production(settings)
    return settings


def validate_production(settings: Settings) -> None:
    try:
        database = make_url(settings.database_url)
    except (ArgumentError, ValueError):
        raise ValueError("Configure a valid production DATABASE_URL") from None
    if (not os.getenv("DATABASE_URL") or database.get_backend_name() != "postgresql"
            or not database.host or not database.database or not database.username
            or not database.password or database.password == "nodesh_dev_password"):
        raise ValueError("Configure production PostgreSQL and a dedicated database password")
    for origin in settings.web_origin.split(","):
        parts = urlsplit(origin.strip())
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.path or parts.query or parts.fragment):
            raise ValueError("Configure explicit HTTPS frontend origins in WEB_ORIGIN")
    if settings.enable_api_docs and settings.swagger_assets is None:
        raise ValueError("Configure local Swagger assets when enabling production API docs")
