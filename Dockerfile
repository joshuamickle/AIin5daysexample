FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PORT=8080

WORKDIR /workspace

# Install uv for deterministic dependency resolution.
COPY --from=ghcr.io/astral-sh/uv:0.5.14 /uv /usr/local/bin/uv

# Copy dependency specification first for layer caching.
COPY pyproject.toml README.md ./
RUN uv sync --no-dev --no-install-project

# Copy application source.
COPY app ./app
COPY scripts ./scripts

RUN useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /workspace/data \
    && chown -R appuser:appuser /workspace

USER appuser

EXPOSE 8080

CMD ["uv", "run", "uvicorn", "app.fast_api_app:app", "--host", "0.0.0.0", "--port", "8080"]
