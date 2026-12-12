import asyncio
import os
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import login
from playwright.sync_api import expect
from telethon import errors

from wardata import telegram_link as link
from wardata import telegram_reader
from wardata.protection import seal, unseal


class FakeTelegram:
    url = "https://example.invalid/synthetic-login"
    session = SimpleNamespace(save=lambda: "synthetic-session")
    count = 0
    scan = False
    two_factor = True
    closed = False

    async def connect(self):
        self.closed = False

    def is_connected(self):
        return not self.closed

    async def is_user_authorized(self):
        return False

    async def disconnect(self):
        self.closed = True

    async def qr_login(self):
        self.expires = datetime.now(UTC) + timedelta(seconds=30)
        self.count += 1
        return self

    async def wait(self):
        if self.count == 1:
            raise TimeoutError
        while not self.scan:
            await asyncio.sleep(0.01)
        if self.two_factor:
            raise errors.SessionPasswordNeededError(request=None)
        return SimpleNamespace(bot=False)

    async def sign_in(self, *, password):
        if password != "synthetic":
            raise errors.PasswordHashInvalidError(request=None)
        return SimpleNamespace(bot=False)


@pytest.fixture
def telegram(local, monkeypatch):
    home = local.home
    paths = [home / n for n in (link.APP, link.SESSION, link.HEARTBEAT, link.LOGOUT)]
    paths[0].touch()
    instance = FakeTelegram()
    monkeypatch.setattr(link, "make_client", lambda home: instance)

    def save(path, value):
        assert not instance.closed and value == "synthetic-session"
        path.write_text("protected")

    monkeypatch.setattr(link, "seal", save)
    yield instance
    for p in paths:
        p.unlink(missing_ok=True)


def until(client, state):
    for _ in range(150):
        r = client.get("/v1/telegram")
        if r.json().get("state") == state:
            return r
        time.sleep(0.02)
    pytest.fail("No transition to " + state)


def test_roles_login_and_cancel(client, local, telegram):
    path = "/v1/telegram"
    assert client.get(path).status_code == 401
    login(client, local, "reader")
    assert client.get(path).status_code == 403
    for action in ("start", "cancel", "disconnect", "password", "forget"):
        assert client.post(path + "/" + action, json={"password": "a"}).status_code == 403
    login(client, local)
    assert client.post(path + "/start").is_success
    assert client.post(path + "/start").status_code == 409
    qr = until(client, "qr")
    assert qr.headers["cache-control"] == "no-store" and qr.json()["image"].startswith(
        "data:image/png;base64,"
    )
    assert "synthetic" not in qr.text and telegram.count == 2
    cookie = client.cookies.get("wd")
    login(client, local)
    assert client.get(path).json() == {"state": "busy"}
    assert client.post(path + "/password", json={"password": "synthetic"}).status_code == 409
    client.cookies.clear()
    client.cookies.set("wd", cookie)
    assert client.post(path + "/cancel").is_success
    assert telegram.closed
    assert client.get(path).json() == {"state": "idle"}


def test_simple_login_and_reader(client, local, telegram, monkeypatch):
    login(client, local)
    telegram.two_factor = False
    telegram.scan = True
    assert client.post("/v1/telegram/start").is_success
    until(client, "waiting")
    reader = Mock()
    monkeypatch.setattr(telegram_reader, "make_client", lambda home, resume: reader)
    register = Mock()
    linked = telegram_reader.LinkedReader(local.home, None, register)
    assert linked.poll() is reader
    register.assert_called_once_with(reader, None)
    assert client.get("/v1/telegram").json() == {"state": "connected"}
    linked.close()
    assert linked.poll() is reader
    assert reader.connect.call_count == 2
    assert client.post("/v1/telegram/disconnect").is_success
    assert linked.poll() is None
    reader.log_out.assert_called_once()
    assert not (local.home / link.SESSION).exists()
    assert (local.home / link.APP).exists()


def test_browser_qr(telegram, page):
    page.get_by_role("link", name="Источники").click()
    page.get_by_role("button", name="Подключить Telegram по QR").click()
    image = page.get_by_role("img", name="QR-код для входа в WarData")
    expect(image).to_be_visible(timeout=9000)
    assert image.evaluate("async el=>{await el.decode();return el.naturalWidth>0}")
    page.set_viewport_size({"width": 360, "height": 812})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    telegram.scan = True
    field = page.get_by_label("Облачный пароль Telegram")
    expect(field).to_be_visible()
    expect(field).to_be_focused()
    for attempt in ("wrong", "synthetic"):
        field.fill(attempt)
        page.get_by_role("button", name="Подтвердить вход").click()
        if attempt == "wrong":
            expect(page.get_by_text("Неверный облачный пароль", exact=False)).to_be_visible()
            expect(field).to_have_value("")
            expect(field).to_be_focused()
            expect(field).to_have_attribute("aria-invalid", "true")
    expect(page.get_by_text("Вход выполнен", exact=False)).to_be_visible()
    expect(image).not_to_be_attached()


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_local_encryption(tmp_path):
    p = tmp_path / "app.dpapi"
    seal(p, "секрет")
    assert "секрет" not in p.read_text()
    assert unseal(p) == "секрет"


def test_manual_reader_and_recovery(client, local, telegram, monkeypatch):
    login(client, local)
    manual = local.home / link.MANUAL
    manual.touch()
    try:
        assert client.get("/v1/telegram").json() == {"state": "manual"}
        assert client.post("/v1/telegram/start").status_code == 409
    finally:
        manual.unlink()
    (local.home / link.SESSION).touch()
    assert client.post("/v1/telegram/forget").status_code == 409
    monkeypatch.setattr(telegram_reader, "make_client", Mock(side_effect=ValueError))
    reader = telegram_reader.LinkedReader(local.home, None, None)
    assert reader.poll() is None
    assert client.get("/v1/telegram").json() == {"state": "unreadable"}
    assert client.post("/v1/telegram/forget").is_success
    assert client.get("/v1/telegram").json() == {"state": "idle"}


@pytest.mark.parametrize("stage", ["seal", "rename"])
def test_storage_failure_revokes(client, local, telegram, monkeypatch, stage):
    login(client, local)
    telegram.scan = True
    telegram.two_factor = False
    telegram.log_out = AsyncMock(return_value=True)
    if stage == "seal":
        monkeypatch.setattr(link, "seal", Mock(side_effect=OSError))
    else:
        monkeypatch.setattr(link.Path, "replace", Mock(side_effect=OSError))
    assert client.post("/v1/telegram/start").is_success
    until(client, "save_failed")
    telegram.log_out.assert_awaited_once()
    assert not (local.home / link.SESSION).exists()


def test_cancel_after_scan(client, local, telegram):
    login(client, local)
    assert client.post("/v1/telegram/start").is_success
    until(client, "qr")
    telegram.is_user_authorized = AsyncMock(return_value=True)
    telegram.log_out = AsyncMock(return_value=True)
    assert client.post("/v1/telegram/cancel").is_success
    telegram.log_out.assert_awaited_once()
    assert not (local.home / link.SESSION).exists()


def test_unknown_key(client, local, telegram, monkeypatch):
    login(client, local)
    (local.home / link.SESSION).touch()
    reader = Mock()
    reader.connect.side_effect = errors.AuthKeyNotFound()
    monkeypatch.setattr(telegram_reader, "make_client", lambda home, resume: reader)
    linked = telegram_reader.LinkedReader(local.home, None, None)
    assert linked.poll() is None
    assert client.get("/v1/telegram").json() == {"state": "unknown_key"}
    assert (local.home / link.SESSION).exists()
    assert client.post("/v1/telegram/forget").is_success
    assert client.post("/v1/telegram/start").is_success
    until(client, "qr")
    assert client.post("/v1/telegram/cancel").is_success
