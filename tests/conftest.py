import os
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from wardata.api import create_app
from wardata.archive import seed
from wardata.local import ROOT, Local


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def local(tmp_path_factory):
    instance = Local(tmp_path_factory.mktemp("test archive"), port())
    try:
        instance.initialize()
        yield instance
    finally:
        if (instance.cluster / "postmaster.pid").exists():
            instance.stop()


@pytest.fixture
def pool(local):
    with local.pool() as pool:
        with pool.connection() as db:
            db.execute(
                "TRUNCATE monitor.copies,monitor.rollups,monitor.alerts,selections,monitor.queries,sources,monitor.samples,audit,previews,throttle,usage CASCADE"
            )
            db.execute(
                "UPDATE settings SET daily_usd=0,quality_approved=false,cleanup=false,epoch=0,ledger_hash='',quota=20000000000"
            )
            (local.home / "revocations").write_bytes(b"")
        yield pool


@pytest.fixture
def client(pool, local):
    with TestClient(
        create_app(local, monitor=False), base_url="http://127.0.0.1", headers={"X-WarData": "1"}
    ) as client:
        yield client


def login(client, local, role="admin"):
    response = client.post(
        "/v1/login", json={"role": role, "password": (local.home / role).read_text()}
    )
    assert response.status_code == 200


@pytest.fixture
def page(local, pool):
    assert (ROOT / "web/dist/index.html").exists(), "Сначала соберите web"
    with pool.connection() as db:
        seed(db)
    endpoint = port()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(local), host="127.0.0.1", port=endpoint, access_log=False, log_level="error"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "chrome"))
            page = browser.new_page(locale="ru-RU")
            page.set_default_timeout(5000)
            errors = []
            page.on("pageerror", lambda e: errors.append(e.message))
            page.goto(f"http://127.0.0.1:{endpoint}")
            page.get_by_label("Локальный ключ").fill((local.home / "admin").read_text())
            page.get_by_role("button", name="Войти").click()
            expect(page.get_by_role("heading", name="Архив")).to_be_visible()
            yield page
            browser.close()
            assert not errors
    finally:
        server.should_exit = True
        thread.join(5)
