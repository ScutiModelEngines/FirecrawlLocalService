"""Admin setup, authentication, settings, supervisor and pass-through. The scraper is a stand-in."""

from __future__ import annotations

import asyncio
import sys
import warnings

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

warnings.filterwarnings("ignore", category=DeprecationWarning)
from starlette.testclient import TestClient  # noqa: E402

from src.app import ATTEMPTS, create_app  # noqa: E402
from src.store import ScraperSettings, SettingsStore  # noqa: E402
from src.supervisor import ScraperSupervisor  # noqa: E402

PASSWORD = "correct horse battery"


class FakeSupervisor:
    def __init__(self):
        self.applied: list[ScraperSettings] = []

    async def apply(self, settings):
        self.applied.append(settings)

    async def stop(self):
        pass


async def echo(request):
    return JSONResponse({"path": request.url.path, "query": request.url.query,
                         "body": (await request.body()).decode(), "headers": dict(request.headers)}, status_code=201)


def stand_in():
    inner = Starlette(routes=[Route("/{path:path}", echo, methods=["GET", "POST", "DELETE"])])
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=inner), base_url="http://127.0.0.1:3003")


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path)


@pytest.fixture
def supervisor():
    return FakeSupervisor()


@pytest.fixture
def client(store, supervisor):
    with TestClient(create_app(store, supervisor, stand_in())) as test_client:
        yield test_client


def sign_up(client, store):
    answer = client.post("/admin/api/setup", json={"code": store.setup_code(), "password": PASSWORD})
    assert answer.status_code == 200, answer.text
    return {"X-Admin-Password": PASSWORD}


def test_first_run_prints_a_code_and_needs_it(tmp_path, capsys):
    store = SettingsStore(tmp_path)
    with TestClient(create_app(store, FakeSupervisor(), stand_in())) as client:
        code = store.setup_code()
        assert code in capsys.readouterr().out
        assert client.get("/admin/api/state").json() == {"needs_setup": True}
        assert client.get("/admin/api/settings", headers={"X-Admin-Password": PASSWORD}).status_code == 401
        assert client.post("/admin/api/setup", json={"code": "wrong", "password": PASSWORD}).status_code == 401
        assert client.post("/admin/api/setup", json={"code": code, "password": "short"}).status_code == 400
        assert client.post("/admin/api/setup", json={"code": code, "password": PASSWORD}).status_code == 200
        assert client.post("/admin/api/setup", json={"code": code, "password": PASSWORD}).status_code == 409
        assert client.get("/admin/api/state").json() == {"needs_setup": False}


def test_a_reset_forgets_the_password_and_makes_a_new_code(client, store):
    sign_up(client, store)
    code = store.reset_password()
    assert not store.has_password() and store.check_setup_code(code)


def test_wrong_passwords_block_further_tries(client, store):
    headers = sign_up(client, store)
    for _ in range(ATTEMPTS):
        assert client.get("/admin/api/settings", headers={"X-Admin-Password": "nope"}).status_code == 401
    assert client.get("/admin/api/settings", headers=headers).status_code == 429


def test_settings_are_saved_applied_and_secrets_stay_secret(client, store, supervisor, tmp_path):
    headers = sign_up(client, store)
    assert client.put("/admin/api/settings", json={"cloud": "auto", "allow_private": False}).status_code == 401
    for bad in ({"cloud": "x", "allow_private": False}, {"cloud": "off", "allow_private": "yes"},
                {"cloud": "off", "allow_private": False, "cloud_key": "a\nb"}):
        assert client.put("/admin/api/settings", json=bad, headers=headers).status_code == 400
    answer = client.put("/admin/api/settings", headers=headers,
                        json={"cloud": "search", "allow_private": True, "cloud_key": "fc-secret"})
    assert answer.status_code == 200 and "fc-secret" not in answer.text and answer.json()["cloud_key_set"]
    assert supervisor.applied[-1] == ScraperSettings("search", "fc-secret", True)
    assert b"fc-secret" not in (tmp_path / "firecrawl.db").read_bytes()
    client.put("/admin/api/settings", headers=headers, json={"cloud": "off", "allow_private": False})
    assert supervisor.applied[-1] == ScraperSettings("off", "fc-secret", False)
    client.put("/admin/api/settings", headers=headers, json={"cloud": "off", "allow_private": False, "cloud_key": ""})
    assert supervisor.applied[-1].cloud_key == ""
    assert PASSWORD.encode() not in (tmp_path / "firecrawl.db").read_bytes()


def test_changing_the_password_replaces_the_old_one(client, store):
    headers = sign_up(client, store)
    assert client.post("/admin/api/password", headers=headers, json={"password": "another long one"}).status_code == 200
    assert client.get("/admin/api/settings", headers=headers).status_code == 401
    assert client.get("/admin/api/settings", headers={"X-Admin-Password": "another long one"}).status_code == 200


def test_the_api_needs_the_token_and_never_passes_it_on(client, store, tmp_path):
    headers = sign_up(client, store)
    assert client.post("/v2/scrape", json={}).status_code == 401
    old = client.post("/admin/api/token", headers=headers).json()["token"]
    token = client.post("/admin/api/token", headers=headers).json()["token"]
    assert token.encode() not in (tmp_path / "firecrawl.db").read_bytes()
    assert client.post("/v2/scrape", json={}, headers={"Authorization": f"Bearer {old}"}).status_code == 401
    answer = client.post("/v2/scrape?a=1", content=b'{"url":"u"}', headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Cookie": "c=1",
        "X-Admin-Password": PASSWORD})
    seen = answer.json()
    assert answer.status_code == 201
    assert (seen["path"], seen["query"], seen["body"]) == ("/v2/scrape", "a=1", '{"url":"u"}')
    assert not {"authorization", "cookie", "x-admin-password"} & set(seen["headers"])


def test_health_is_open_and_says_whether_the_scraper_answers(client):
    assert client.get("/health").json() == {"status": "ok", "ready": False}  # the stand-in answers 201
    assert "Firecrawl Local" in client.get("/").text


def test_only_saved_settings_reach_the_scraper():
    supervisor = ScraperSupervisor(["scraper"], {
        "PATH": "p", "FIRECRAWL_LOCAL_ALLOW_PRIVATE": "true", "FIRECRAWL_API_KEY": "old",
        "FIRECRAWL_LOCAL_TOKEN": "old", "FIRECRAWL_CHROME_PATH": "/c"})
    command, env = supervisor.launch(ScraperSettings())
    assert command == ["scraper"] and env == {"PATH": "p", "FIRECRAWL_CHROME_PATH": "/c", "FIRECRAWL_CLOUD": "off"}
    command, env = supervisor.launch(ScraperSettings("auto", "k", True))
    assert command == ["scraper", "--allow-private"]
    assert (env["FIRECRAWL_CLOUD"], env["FIRECRAWL_API_KEY"]) == ("auto", "k")


async def test_the_supervisor_restarts_a_dead_child_and_stops_a_live_one(tmp_path):
    log = tmp_path / "starts"
    script = (f"import os,sys,time; open({str(log)!r},'a').write(os.environ['FIRECRAWL_CLOUD']+' ');"
              "time.sleep(0 if os.environ['FIRECRAWL_CLOUD']=='off' else 60)")

    class Script(ScraperSupervisor):
        def launch(self, settings):
            command, env = super().launch(settings)
            return command[:3], env

    supervisor = Script([sys.executable, "-c", script], restart_seconds=0.05)

    async def wait_for(check):
        async with asyncio.timeout(20):
            while not (log.exists() and check(log.read_text().split())):
                await asyncio.sleep(0.05)

    await supervisor.apply(ScraperSettings("off"))
    await wait_for(lambda starts: starts.count("off") >= 2)
    await supervisor.apply(ScraperSettings("auto"))
    await wait_for(lambda starts: "auto" in starts)
    async with asyncio.timeout(15):
        await supervisor.stop()
    assert log.read_text().split().count("auto") == 1
