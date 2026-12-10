FROM node:22-alpine AS swagger

WORKDIR /assets
RUN npm pack --ignore-scripts swagger-ui-dist@5.36.0 \
    && tar -xzf swagger-ui-dist-5.36.0.tgz package/swagger-ui-bundle.js package/swagger-ui.css package/LICENSE

FROM python:3.13-alpine3.25

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SWAGGER_ASSETS_DIR=/app/swagger

WORKDIR /app

RUN apk upgrade --no-cache \
    && apk add --no-cache poppler-utils tesseract-ocr tesseract-ocr-data-eng

COPY apps/api/pyproject.toml ./pyproject.toml
COPY apps/api/constraints.txt ./constraints.txt
COPY apps/api/src ./src
COPY apps/api/alembic.ini ./alembic.ini
COPY apps/api/migrations ./migrations
COPY --from=swagger /assets/package /app/swagger

RUN pip install --no-cache-dir --constraint constraints.txt . \
    && python -m pip uninstall --yes pip setuptools \
    && rm -rf /usr/local/lib/python3.13/ensurepip \
    && addgroup -g 10001 nodesh \
    && adduser -D -H -u 10001 -G nodesh nodesh \
    && install -d -o nodesh -g nodesh /app/uploads
USER nodesh

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn nodesh_api.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log"]
