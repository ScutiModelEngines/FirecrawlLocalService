"""The web app: admin page and API, health check, and the token-checked pass-through to the scraper."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from src.store import CLOUD_MODES, SettingsStore
from src.supervisor import ScraperSupervisor

logger = logging.getLogger(__name__)

PAGE = Path(__file__).resolve().parents[1] / "web" / "index.html"
MIN_PASSWORD = 12
MAX_PASSWORD = 200
MAX_CLOUD_KEY = 500
MAX_BODY_BYTES = 5 * 1024 * 1024
ATTEMPTS = 5
BLOCK_SECONDS = 60.0


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class AttemptGate:
    """Checks one password or setup code at a time and blocks after too many wrong ones."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._failures: list[float] = []

    async def check(self, verify: Callable[[], bool]) -> None:
        """Run the blocking `verify`; raise ApiError 401 when it fails, 429 while blocked."""
        async with self._lock:  # parallel guesses cannot slip past the count
            now = self._clock()
            self._failures = [at for at in self._failures if now - at < BLOCK_SECONDS]
            if len(self._failures) >= ATTEMPTS:
                raise ApiError(429, "Too many wrong tries. Wait a minute.")
            if not await asyncio.to_thread(verify):
                self._failures.append(now)
                raise ApiError(401, "Wrong password or setup code.")


def _new_password(value: object) -> str:
    # Printable ASCII only: the password travels in a request header.
    if not (isinstance(value, str) and MIN_PASSWORD <= len(value) <= MAX_PASSWORD
            and value.isascii() and value.isprintable() and value == value.strip()):
        raise ApiError(400, f"Use {MIN_PASSWORD} to {MAX_PASSWORD} letters, digits or symbols, "
                            "without spaces at the ends.")
    return value


async def _body(request: Request) -> dict:
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ApiError(400, "Send a JSON object.")
    return data


class Gatekeeper:
    """Request handlers. `scraper` is an HTTP client whose base address is the child process."""

    def __init__(self, store: SettingsStore, supervisor: ScraperSupervisor, scraper: httpx.AsyncClient) -> None:
        self._store = store
        self._supervisor = supervisor
        self._scraper = scraper
        self._gate = AttemptGate()
        self._setup_lock = asyncio.Lock()

    async def page(self, request: Request) -> Response:
        return FileResponse(PAGE, headers={"Cache-Control": "no-store"})

    async def health(self, request: Request) -> Response:
        return JSONResponse({"status": "ok", "ready": await self._ready()})

    async def state(self, request: Request) -> Response:
        return JSONResponse({"needs_setup": not await asyncio.to_thread(self._store.has_password)})

    async def setup(self, request: Request) -> Response:
        data = await _body(request)
        async with self._setup_lock:
            if await asyncio.to_thread(self._store.has_password):
                raise ApiError(409, "A password is already set.")
            code = str(data.get("code") or "").strip()
            await self._gate.check(lambda: self._store.check_setup_code(code))
            await asyncio.to_thread(self._store.set_password, _new_password(data.get("password")))
        return JSONResponse({"ok": True})

    async def settings(self, request: Request) -> Response:
        await self._require_admin(request)
        if request.method == "PUT":
            await self._save(await _body(request))
        saved = await asyncio.to_thread(self._store.scraper_settings)
        return JSONResponse({
            "cloud": saved.cloud,
            "cloud_modes": list(CLOUD_MODES),
            "cloud_key_set": bool(saved.cloud_key),
            "allow_private": saved.allow_private,
            "token_set": await asyncio.to_thread(self._store.has_token),
            "ready": await self._ready(),
        })

    async def token(self, request: Request) -> Response:
        await self._require_admin(request)
        token = await asyncio.to_thread(self._store.new_token)
        return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})

    async def password(self, request: Request) -> Response:
        await self._require_admin(request)
        new = _new_password((await _body(request)).get("password"))
        await asyncio.to_thread(self._store.set_password, new)
        return JSONResponse({"ok": True})

    async def proxy(self, request: Request) -> Response:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not await asyncio.to_thread(self._store.check_token, token.strip()):
            return JSONResponse({"success": False, "code": "UNAUTHORIZED",
                                 "error": "Send the API token as a Bearer token."}, status_code=401)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY_BYTES:
                return JSONResponse({"success": False, "error": "The request is too large."}, status_code=413)
        # Only these headers go on. The token must not: the scraper would pass it to Firecrawl Cloud.
        headers = {"accept-encoding": "identity"}
        for name in ("content-type", "accept"):
            if name in request.headers:
                headers[name] = request.headers[name]
        target = self._scraper.build_request(
            request.method, request.url.path, params=request.url.query or None, content=bytes(body), headers=headers
        )
        try:
            answer = await self._scraper.send(target, stream=True)
        except httpx.TimeoutException:
            return JSONResponse({"success": False, "error": "The scraper did not answer in time."}, status_code=504)
        except httpx.HTTPError:
            return JSONResponse({"success": False, "error": "The scraper is not running yet."}, status_code=502)
        kept = {name: answer.headers[name] for name in ("content-type", "content-encoding") if name in answer.headers}
        return StreamingResponse(answer.aiter_raw(), status_code=answer.status_code, headers=kept,
                                 background=BackgroundTask(answer.aclose))

    async def _save(self, data: dict) -> None:
        cloud, allow_private, cloud_key = data.get("cloud"), data.get("allow_private"), data.get("cloud_key")
        if cloud not in CLOUD_MODES or not isinstance(allow_private, bool):
            raise ApiError(400, "Choose a cloud mode and on or off for private addresses.")
        if cloud_key is not None:
            if not (isinstance(cloud_key, str) and len(cloud_key) <= MAX_CLOUD_KEY
                    and cloud_key.isascii() and (cloud_key.isprintable() or not cloud_key)):
                raise ApiError(400, "That is not a valid API key.")
            cloud_key = cloud_key.strip()
        await asyncio.to_thread(self._store.save_scraper_settings, cloud, allow_private, cloud_key)
        await self._supervisor.apply(await asyncio.to_thread(self._store.scraper_settings))

    async def _require_admin(self, request: Request) -> None:
        password = request.headers.get("x-admin-password", "")
        if not password:
            raise ApiError(401, "Sign in first.")
        await self._gate.check(lambda: self._store.check_password(password))

    async def _ready(self) -> bool:
        try:
            return (await self._scraper.get("/health", timeout=3.0)).status_code == 200
        except httpx.HTTPError:
            return False


def create_app(store: SettingsStore, supervisor: ScraperSupervisor, scraper: httpx.AsyncClient) -> Starlette:
    keeper = Gatekeeper(store, supervisor, scraper)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        if not await asyncio.to_thread(store.has_password):
            code = await asyncio.to_thread(store.setup_code)
            print(f"First run: open the admin page and enter the setup code {code}", flush=True)
        await supervisor.apply(await asyncio.to_thread(store.scraper_settings))
        try:
            yield
        finally:
            await supervisor.stop()
            await scraper.aclose()

    async def refused(request: Request, error: ApiError) -> Response:
        return JSONResponse({"error": error.message}, status_code=error.status)

    return Starlette(
        routes=[
            Route("/", keeper.page),
            Route("/health", keeper.health),
            Route("/admin/api/state", keeper.state),
            Route("/admin/api/setup", keeper.setup, methods=["POST"]),
            Route("/admin/api/settings", keeper.settings, methods=["GET", "PUT"]),
            Route("/admin/api/token", keeper.token, methods=["POST"]),
            Route("/admin/api/password", keeper.password, methods=["POST"]),
            Route("/v2/{path:path}", keeper.proxy, methods=["GET", "POST", "DELETE"]),
        ],
        exception_handlers={ApiError: refused},
        lifespan=lifespan,
    )
