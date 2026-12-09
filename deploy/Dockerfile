# For repeatable releases, pin both base image references to tested digests.
ARG UV_IMAGE=ghcr.io/astral-sh/uv:latest
ARG PYTHON_IMAGE=python:3.11-slim
FROM ${UV_IMAGE} AS uvbin
FROM ${PYTHON_IMAGE}
COPY --from=uvbin /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    UV_CACHE_DIR=/tmp/uv-cache
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
COPY app/ ./app/
RUN uv sync --locked --no-dev --no-editable --python /usr/local/bin/python \
    && rm -rf /tmp/uv-cache
ENV PATH="/app/.venv/bin:$PATH"
USER 65532:65532
ENTRYPOINT ["uv", "run", "--no-sync", "--no-dev", "--env-file", "/config/server.env", "python"]
CMD ["-m", "app.web.cli", "serve"]
