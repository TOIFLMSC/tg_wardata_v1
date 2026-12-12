import os
import threading
import time

import pytest
import uvicorn
from conftest import port
from playwright.sync_api import expect, sync_playwright

from wardata.api import create_app
from wardata.archive import seed
from wardata.local import ROOT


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


def test_ui(page):
    page.get_by_label("Поиск по тексту").fill("орлова")
    page.get_by_role("button", name="Найти").click()
    page.locator(".entry").click()
    expect(page.locator("article")).to_contain_text("Север")
    page.get_by_text("Телеметрия").click()
    expect(page.get_by_text("Данные актуальны", exact=False)).to_be_visible()
    page.locator("input[type=range]").press("ArrowLeft")
    expect(page.get_by_text("Нет замера").first).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 812})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("link", name="Поиск").click()
    page.locator(".entry").click()
    expect(page.locator("article")).to_be_visible()
    page.get_by_text("К результатам", exact=False).click()
    expect(page.locator(".entry")).to_be_visible()
    page.get_by_text("Выйти").click()
    expect(page.get_by_label("Локальный ключ")).to_be_visible()
