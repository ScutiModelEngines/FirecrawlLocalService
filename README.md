# FirecrawlLocalService

Firecrawl Local is a self-hosted scraper that turns web pages into Markdown behind a Firecrawl-compatible `/v2` API. It runs as one container on LAN port `29653`, with an admin page for its settings. [Upstream quickstart](https://docs.firecrawl.dev/quickstarts/firecrawl-local), AGPL-3.0.

Upstream publishes no Docker image, so the `Dockerfile` compiles the `firecrawl-local` crate (`SERVICE_VERSION`), adds Chromium, and puts a small Python app (`src/`) in front of it.

## Install on the server

```bash
cd /media/ZimaOS-HD/Apps/ModelEngines
git clone https://github.com/ScutiModelEngines/FirecrawlLocalService.git
cd FirecrawlLocalService
docker compose up -d --build
docker compose logs | grep "setup code"
```

The first build compiles Rust, so it takes several minutes and needs a few GB of free memory. Update later with `git pull` and `docker compose up -d --build`.

From Windows, `run.bat deploy` copies the folder to the server instead, without `.git` and `.venv`. Do not use it on a cloned folder.

## First run

1. Open `http://scutiserver1.local:29653`.
2. Enter the setup code from the log and choose an admin password.
3. Press **Make new token** and copy it. It is shown once.

Check it, with your token in place of `TOKEN`:

```bash
curl -H "Authorization: Bearer TOKEN" -H "Content-Type: application/json" -d '{"url":"https://example.com","formats":["markdown"]}' http://scutiserver1.local:29653/v2/scrape
```

## Use

- Base URL: `http://scutiserver1.local:29653`, or `http://host.docker.internal:29653` from a container on the same server. Send the token as a Bearer token.
- Routes: `POST /v2/scrape`, `POST /v2/map`, `/v2/crawl`, `/v2/batch/scrape`. Other `/v2` routes, such as search, belong to Firecrawl Cloud and work only when **Firecrawl Cloud use** is not off.
- `GET /health` needs no token. `ready` says whether the scraper answers.

## Settings

All on the admin page, saved in the `firecrawl_data` volume: API token, Firecrawl Cloud use and key, private and LAN addresses, admin password. Passwords and the token are stored as hashes, the cloud key encrypted with a key file in the same volume. Saving the scraper settings restarts the scraper.

`.env` is optional and holds only `SERVICE_VERSION`, `SERVICE_PORT` and `SERVICE_BIND`.

Forgotten password:

```bash
docker compose exec firecrawl-local python -m src.reset_password
```

## Limits

- The page is plain HTTP: use it on a trusted network only.
- Private and LAN targets are refused unless you allow them on the page.
- Crawl and batch jobs live in memory: they expire after an hour and end when the scraper restarts.
- The local engine skips the `json` and `summary` formats and ignores browser `actions`.
- Back up the `firecrawl_data` volume to keep the settings.
- `seccomp_profile.json` is [Playwright's profile](https://github.com/microsoft/playwright/blob/main/utils/docker/seccomp_profile.json). It lets the Chrome sandbox create user namespaces. Do not replace it with `seccomp=unconfined`.

## Tests

```bash
uv run pytest -q
```
