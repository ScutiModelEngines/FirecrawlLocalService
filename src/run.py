"""Start the admin app (the container's main process)."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import uvicorn

from src.app import create_app
from src.store import SettingsStore
from src.supervisor import ScraperSupervisor

DATA_DIR = Path("/data")
PORT = 3002  # inside the container; compose publishes it
SCRAPER_PORT = 3003  # loopback only
SCRAPE_SECONDS = 300.0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    supervisor = ScraperSupervisor(
        ["firecrawl-local", "serve", "--host", "127.0.0.1", "--port", str(SCRAPER_PORT)]
    )
    scraper = httpx.AsyncClient(base_url=f"http://127.0.0.1:{SCRAPER_PORT}", timeout=SCRAPE_SECONDS, trust_env=False)
    app = create_app(SettingsStore(DATA_DIR), supervisor, scraper)
    uvicorn.run(app, host="0.0.0.0", port=PORT, access_log=False)  # noqa: S104 - published by compose


if __name__ == "__main__":
    main()
