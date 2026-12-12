from playwright.sync_api import expect


def test_channel_search(page, pool):
    with pool.connection() as db:
        db.execute("""INSERT INTO sources(origin,external_id,title,handle,permissions,basis)
            SELECT 'synthetic',i::text,case when i in (987,988) then 'Музей' else 'Тест '||i end,
            'channel_'||i,'{archive,read}'::text[],'test' FROM generate_series(1,1000) i""")
    page.get_by_role("link", name="Импорт").click()
    selector = page.get_by_role("combobox", name="Канал")
    selector.fill("УЗЕ")
    expect(page.get_by_role("option", name="Музей")).to_have_count(2)
    selector.press("ArrowDown")
    selector.press("Enter")
    expect(selector).to_have_value("Музей · @channel_988")
    selector.fill("@nothing")
    expect(page.get_by_text("Ничего не найдено")).to_be_visible()
    start = page.get_by_text("Запустить импорт")
    expect(start).to_be_disabled()
    selector.press("Escape")
    expect(selector).to_have_value("Музей · @channel_988")
    selector.fill("@CHANNEL_987")
    selector.press("Enter")
    expect(selector).to_have_value("Музей · @channel_987")
    expect(page.get_by_text("Фото запрещено допуском", exact=False)).to_be_visible()
    expect(page.get_by_text("Без сохранения вложений", exact=False)).to_be_visible()
    page.get_by_label("Какие публикации читать").select_option("dates")
    page.locator("input[type=date]").first.fill("2025-01-01")
    page.locator("input[type=date]").last.fill("2025-01-31")
    start.click()
    expect(page.get_by_role("heading", name="Очередь")).to_be_visible()
    with pool.connection() as db:
        row = db.execute(
            "SELECT handle,spec FROM imports i JOIN sources s ON s.id=i.source_id"
        ).fetchone()
        assert row["handle"] == "channel_987" and row["spec"]["end"] == "2025-01-31"


def test_storage(page):
    page.get_by_role("link", name="Хранилище").click()
    expect(page.get_by_text("Мало данных", exact=False)).to_be_visible()
    page.get_by_label("Горизонт").select_option("30")
    page.get_by_label("Свой темп", exact=False).fill("1")
    expect(page.get_by_text("Через 30 дн.", exact=False)).to_be_visible()
    page.get_by_role("button", name="Рассчитать без удаления").click()
    expect(page.get_by_text("Можно освободить", exact=False)).to_be_visible()
    page.get_by_role("button", name="Подтвердить правила").click()
    expect(page.get_by_text("Автоочистка выключена", exact=False)).to_be_visible()


def test_create_edit(page):
    page.get_by_role("link", name="Источники").click()
    page.get_by_label("Тип источника").select_option("synthetic")
    page.get_by_label("Имя или ссылка").fill("city_news")
    page.get_by_label("Фото", exact=True).first.uncheck()
    page.get_by_text("Проверить канал", exact=True).click()
    page.get_by_text("Создать источник").click()
    expect(page.get_by_role("heading", name="city_news")).to_be_visible()
    expect(page.get_by_label("Фото", exact=True).first).not_to_be_checked()
    page.get_by_label("Аудио", exact=True).first.uncheck()
    page.get_by_text("Сохранить правила").click()
    expect(page.get_by_text("Правила № 2", exact=False)).to_be_visible()
    page.get_by_label("Опрос, секунд").fill("600")
    page.get_by_text("Сохранить правила").click()
    expect(page.get_by_text("Правила № 3", exact=False)).to_be_visible()
    page.get_by_role("link", name="Импорт").click()
    selector = page.get_by_role("combobox", name="Канал")
    selector.fill("city")
    expect(page.get_by_role("option", name="city_news")).to_be_visible()
    selector.press("Enter")
    expect(page.get_by_text("Фото выключено · Видео включено · Аудио выключено")).to_be_visible()
