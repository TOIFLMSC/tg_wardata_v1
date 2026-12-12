from playwright.sync_api import expect


def test_local_models(page):
    page.get_by_role("link", name="Модели", exact=True).click()
    expect(page.get_by_text("Ключ OpenAI", exact=False)).to_be_visible()
    row = page.locator("summary", has_text="Текст · basic")
    previous = row.inner_text()
    row.click()
    page.get_by_role("button", name="Проверить и сохранить").click()
    expect(row).not_to_have_text(previous)
    page.get_by_text("Справочник имён", exact=False).click()
    page.get_by_label("Основное название").fill("экспедиция")
    page.get_by_label("Варианты через запятую").fill("поход, путешествие")
    page.get_by_text("Сохранить запись").click()
    expect(page.get_by_text("экспедиция · поход, путешествие")).to_be_visible()
    page.get_by_role("link", name="Поиск").click()
    page.get_by_text("Исправить разметку").click()
    page.get_by_label("Новое значение").fill("Орлова")
    page.get_by_text("Применить поправку").click()
    expect(page.locator("dd", has_text="Орлова").first).to_be_visible()
