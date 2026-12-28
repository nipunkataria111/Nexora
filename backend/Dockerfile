# syntax=docker/dockerfile:1
# One image, two entry points (API and worker). UNVERIFIED: written without a running Docker daemon (see docs/history/PRODUCTION_READINESS_CHECKLIST.md).
# No secret is baked in: configuration comes from the environment / secret store at run time (.env is excluded by .dockerignore).

FROM python:3.12-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY alembic ./alembic
COPY alembic.ini ./
RUN uv sync --frozen --no-dev

FROM python:3.12-slim
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin nexus
WORKDIR /app
COPY --from=build --chown=nexus:nexus /app /app
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2).status == 200 else 1)"
# API by default; the worker runs the same image with: python -m nexus.worker
CMD ["uvicorn", "--factory", "nexus.composition:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
