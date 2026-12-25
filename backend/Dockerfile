FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.13-slim AS base
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
ENV PATH="/srv/.venv/bin:$PATH"
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
RUN useradd --create-home appuser
USER appuser
EXPOSE 8000

FROM base AS dev
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "app"]

FROM base AS production
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
