# syntax=docker/dockerfile:1
# Firecrawl Local publishes no image or binary, so compile the pinned crate.
FROM rust:1-bookworm AS build
ARG FIRECRAWL_LOCAL_VERSION=0.1.1
RUN cargo install firecrawl-local --version "${FIRECRAWL_LOCAL_VERSION}" --locked --root /out

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
# chromium renders JavaScript pages.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates chromium fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 firecrawl \
    && install -d -o firecrawl -m 700 /data

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY web ./web
COPY --from=build /out/bin/firecrawl-local /usr/local/bin/firecrawl-local
# Non-root: Chrome does not start its sandbox as root.
USER firecrawl
EXPOSE 3002
CMD ["python", "-m", "src.run"]
