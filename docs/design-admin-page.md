# Admin page for FirecrawlLocalService

**Goal:** every setting that can change at run time is stored in a database and edited on a web page.

## Shape

One container, one port (`29653`). A small Python app (Starlette, uvicorn, httpx) is the main process. It runs `firecrawl-local serve` as a child on `127.0.0.1` inside the container and restarts it when a setting changes.

| Path | Access | Does |
|---|---|---|
| `/` | open | admin page |
| `/health` | open | 200, with `ready` true when the scraper answers |
| `/admin/api/...` | `X-Admin-Password` header | read and change settings |
| `/v2/...` | `Authorization: Bearer <API token>` | passed to the scraper |

The child listens on loopback only, so it needs no token and no allowed-host list. `SERVICE_ALLOWED_HOSTS` and `FIRECRAWL_LOCAL_TOKEN` are removed.

## Settings on the page

| Setting | Default | Stored |
|---|---|---|
| API token | none: every `/v2` call is refused until one is made | SHA-256 hash; shown once when made |
| Cloud use: `off`, `search`, `auto` | `off` | plain |
| Firecrawl Cloud API key | empty | encrypted; never sent back |
| Allow private and LAN addresses | off | plain |
| Admin password (12 characters or more) | set on first run | scrypt hash |

Database: `/data/firecrawl.db` in a named volume. The encryption key is `/data/secret.key`, made on first start, readable by the service user only.

## First run

While no admin password exists, the app prints a one-time setup code to the container log. The page asks for that code and a new password. A forgotten password is cleared with a command in the container (`python -m src.reset_password`), after which a new setup code is printed.

## Safety

- Five wrong passwords or setup codes in a minute block further tries for a minute.
- Saving settings restarts the scraper. Running crawl and batch jobs are lost; the page says so.
- If the scraper exits, the app starts it again after a short delay.
- The page uses relative addresses and can be framed, so ServiceHub can show it.

## What stays in `.env`

`.env` is optional and holds only what no page can change: `SERVICE_VERSION` (image build) and `SERVICE_PORT`. `docker-compose.yml` has defaults for both.

## Other engines

`OmniRouteService` and `FreeLLMApiService` do not change. Their `.env` values have no control in their own dashboards.

## Workspace ruling

Added to the workspace `AGENTS.md`:

> A new project keeps every setting and secret that can change at run time in its database, edited in its web UI; a service that has settings and no UI gets one. `.env` is allowed only for values no web UI can change: what is needed before the app starts (port, image version, bind address) and settings of a third-party app that offers no UI for them. Secrets in the database are hashed when only compared, otherwise encrypted with a key file in the data volume. Existing projects change only when asked.

## Moving an existing install

Pull, run `docker compose up -d --build`, open the page, enter the setup code from `docker compose logs`, set a password, make an API token, and paste it into Armory Admin as the Firecrawl Local token. Old `.env` entries other than the two above are ignored.

## Tests

`tests/test_app.py`: first-run setup, password and token checks, lockout, secrets never returned, settings turned into the child's environment, proxy forwarding with a stand-in scraper.

```
uv run pytest -q
```

## Not in scope

More than one API token, per-caller limits, request history, HTTPS.
