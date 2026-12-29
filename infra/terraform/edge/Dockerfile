FROM ghcr.io/astral-sh/uv:0.9.18 AS uv
FROM python:3.12-slim AS base
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 GRIGO_STORAGE=disabled
COPY packages/ packages/
COPY fixtures/demo.json fixtures/demo.json
USER 10001:10001
EXPOSE 8000

FROM base AS control
COPY apps/control-api/ apps/control-api/
COPY workers/ai/ workers/ai/
CMD ["uvicorn","main:app","--app-dir","apps/control-api","--host","0.0.0.0","--port","8000","--no-access-log"]

FROM base AS runtime
COPY apps/runtime-api/ apps/runtime-api/
CMD ["uvicorn","runtime:app","--app-dir","apps/runtime-api","--host","0.0.0.0","--port","8000","--no-access-log"]
