FROM node:22-alpine AS swagger

WORKDIR /assets
RUN npm pack --ignore-scripts swagger-ui-dist@5.36.0 \
    && tar -xzf swagger-ui-dist-5.36.0.tgz package/swagger-ui-bundle.js package/swagger-ui.css package/LICENSE

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SWAGGER_ASSETS_DIR=/app/swagger

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

COPY apps/api/pyproject.toml ./pyproject.toml
COPY apps/api/constraints.txt ./constraints.txt
COPY apps/api/src ./src
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/migrations ./migrations
COPY --from=swagger /assets/package /app/swagger

RUN pip install --no-cache-dir --constraint constraints.txt . \
    && groupadd --gid 10001 nodesh \
    && useradd --uid 10001 --gid 10001 --no-create-home nodesh \
    && install -d -o nodesh -g nodesh /app/uploads
USER nodesh

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn nodesh_api.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
