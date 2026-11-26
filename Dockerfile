# Firecrawl Local publishes no image or binary, so compile the pinned crate.
FROM rust:1-bookworm AS build
ARG FIRECRAWL_LOCAL_VERSION=0.1.1
RUN cargo install firecrawl-local --version "${FIRECRAWL_LOCAL_VERSION}" --locked --root /out

FROM debian:bookworm-slim
# chromium renders JavaScript pages; curl serves the health check.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates chromium curl fonts-liberation \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 firecrawl
COPY --from=build /out/bin/firecrawl-local /usr/local/bin/firecrawl-local
# Non-root: Chrome does not start its sandbox as root.
USER firecrawl
EXPOSE 3002
