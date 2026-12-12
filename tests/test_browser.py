from playwright.sync_api import expect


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


def test_full_search(page):
    page.get_by_text("Фильтры и поиск по фото").click()
    page.get_by_label("Поиск по тексту").fill("экспозиция")
    page.get_by_label("Выдача").select_option("all")
    page.get_by_label("С какого дня").fill("2025-05-24")
    page.get_by_role("button", name="Применить").click()
    expect(page.get_by_text("Совпало 1", exact=False)).to_be_visible()
    expect(page.locator("article")).to_contain_text("Север")
    page.set_viewport_size({"width": 390, "height": 812})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
