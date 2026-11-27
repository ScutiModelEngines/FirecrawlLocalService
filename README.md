# FirecrawlLocalService

Firecrawl Local is a self-hosted scraper that turns web pages into Markdown behind a Firecrawl-compatible `/v2` API. It runs as one container on LAN port `29653`, with no database and no dashboard. [Upstream quickstart](https://docs.firecrawl.dev/quickstarts/firecrawl-local), AGPL-3.0.

Upstream publishes no Docker image, so the `Dockerfile` compiles the `firecrawl-local` crate (`SERVICE_VERSION`) and adds Chromium.

## Deploy

From Windows, run `run.bat` and choose **1 Deploy**, or run `run.bat deploy`. This copies the folder to `lex@scutiserver1.local:/media/ZimaOS-HD/Apps/ModelEngines/` for manual startup on the server. Deploy only from a folder with no local `.env`, or it overwrites the server's copy.

## First run on the server

1. Open `/media/ZimaOS-HD/Apps/ModelEngines/FirecrawlLocalService`. Copy `.env.example` to `.env`, restrict permissions with `chmod 600 .env`, and set `FIRECRAWL_LOCAL_TOKEN` to the output of `openssl rand -hex 32`.
2. Run `docker compose up -d --build`. The first build compiles Rust, so it takes several minutes and needs a few GB of free memory.
3. Check it, with your token in place of `TOKEN`:

```bash
curl -H "Authorization: Bearer TOKEN" http://scutiserver1.local:29653/health
curl -H "Authorization: Bearer TOKEN" -H "Content-Type: application/json" -d '{"url":"https://example.com","formats":["markdown"]}' http://scutiserver1.local:29653/v2/scrape
```

## Use

- Base URL: `http://scutiserver1.local:29653`, or `http://host.docker.internal:29653` from a container on the same server. Send the token as a Bearer token.
- Local routes: `POST /v2/scrape`, `POST /v2/map`, `/v2/crawl`, `/v2/batch/scrape`, `GET /health`. Other `/v2` routes, such as search, belong to Firecrawl Cloud and follow `FIRECRAWL_CLOUD` (default `off`).
- `GET /health` needs the token too.

## Limits

- A `403 HOST_NOT_ALLOWED` answer means the name or IP you called is missing from `SERVICE_ALLOWED_HOSTS`.
- Private and LAN targets are refused unless `FIRECRAWL_LOCAL_ALLOW_PRIVATE=true`.
- Crawl and batch jobs live in memory: they expire after an hour and end when the container restarts. Nothing needs a backup except `.env`.
- The local engine skips the `json` and `summary` formats and ignores browser `actions`.
- `seccomp_profile.json` is [Playwright's profile](https://github.com/microsoft/playwright/blob/main/utils/docker/seccomp_profile.json). It lets the Chrome sandbox create user namespaces. Do not replace it with `seccomp=unconfined`.
