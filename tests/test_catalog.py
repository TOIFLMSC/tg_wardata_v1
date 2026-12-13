import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from conftest import login
from playwright.sync_api import expect
from telethon import errors, functions, types

from wardata import catalog, telegram_link

URL = "/v1/telegram/catalog"
FLAGS = {"photo": True, "audio": True, "video": False}


def channel(i, **kwargs):
    params = {
        "id": i,
        "title": f"Канал {i}",
        "username": f"channel_{i}",
        "photo": None,
        "date": None,
        "broadcast": True,
    }
    return types.Channel(**(params | kwargs))


def dialog(entity, **kwargs):
    params = {
        "folder_id": None,
        "unread_count": 0,
        "unread_mentions_count": 0,
        "unread_mark": False,
        "notify_settings": types.PeerNotifySettings(),
    }
    return SimpleNamespace(
        entity=entity, dialog=SimpleNamespace(**(params | kwargs)), message="private"
    )


class Telegram:
    fail = None

    async def __call__(self, request):
        if self.fail:
            raise self.fail
        if isinstance(request, functions.account.GetNotifySettingsRequest):
            return types.PeerNotifySettings(mute_until=datetime.now(UTC) + timedelta(days=1))
        peer = types.InputPeerChannel
        title = types.TextWithEntities
        return SimpleNamespace(
            filters=[
                types.DialogFilter(
                    2,
                    title("Новости", []),
                    [peer(1, 0)],
                    [peer(2, 0), peer(3, 0)],
                    [peer(3, 0)],
                    broadcasts=True,
                    exclude_archived=True,
                    exclude_read=True,
                    exclude_muted=True,
                ),
                types.DialogFilterChatlist(3, title("Город", []), [], [peer(2, 0), peer(3, 0)]),
                types.DialogFilterChatlist(4, title("private", []), [], [peer(6, 0)]),
            ]
        )

    async def iter_dialogs(self, *, ignore_migrated):
        yield dialog(channel(1), folder_id=1)
        yield dialog(channel(2))
        yield dialog(channel(2))
        yield dialog(channel(3))
        yield dialog(channel(4), unread_count=2)
        yield dialog(channel(5), unread_mentions_count=1)
        yield dialog(channel(6, username=None))
        yield dialog(channel(7, noforwards=True))
        yield dialog(channel(8, restricted=True))
        yield dialog(channel(9, broadcast=False, megagroup=True))
        yield dialog(types.User(10, first_name="private"))
        yield dialog(channel(11, left=True))


def test_public_link_without_subscription():
    from wardata.reader import Unavailable
    from wardata.reader import channel as resolve

    item = channel(11, username="example", left=True)
    client = SimpleNamespace(get_entity=lambda _: item)
    assert resolve(client, "example", "11") is item
    with pytest.raises(Unavailable):
        resolve(client, "example", "12")
    item.noforwards = True
    with pytest.raises(Unavailable):
        resolve(client, "example", "11")


def test_active_handle():
    aliases = [types.Username("First", active=False), types.Username("LiveName", active=True)]
    assert catalog.public_handles(channel(1, username=None, usernames=aliases)) == ["livename"]


def test_discovery():
    tg = Telegram()
    data = asyncio.run(catalog.discover(tg))
    assert "private" not in json.dumps(data)
    assert [i["folders"] for i in data["items"]] == [["archive", "2"], ["2", "3"], ["3"], [], ["2"]]
    assert [f["title"] for f in data["folders"]] == ["Архив", "Новости", "Город"]
    tg.fail = OSError()
    data = asyncio.run(catalog.discover(tg))
    assert data["folders_unavailable"] and len(data["items"]) == 5


@pytest.fixture
def directory(local, pool, monkeypatch):
    home = local.home
    marker = home / telegram_link.MANUAL
    marker.touch()
    monkeypatch.setattr(catalog, "seal", lambda path, data: path.write_text(data, "utf-8"))
    monkeypatch.setattr(catalog, "unseal", lambda path: path.read_text("utf-8"))
    reader = catalog.Directory(home, pool)
    tg = Telegram()
    tg.loop = asyncio.new_event_loop()
    reader.tick(tg)

    def populate():
        (home / catalog.WANTED).touch()
        reader.tick(tg)
        tg.loop.run_until_complete(reader.task)

    try:
        yield tg, populate
    finally:
        reader.tick(None)
        tg.loop.close()
        marker.unlink(missing_ok=True)


def test_demand_and_registration(directory, client, pool, local):
    tg, populate = directory
    login(client, local, "reader")
    for url in (URL, URL + "/add"):
        assert client.post(url, json={}).status_code == 403
    login(client, local)
    assert client.post(URL, json={}).json() == {"loading": True}
    populate()
    result = client.post(URL, json={}).json()
    assert len(result["items"]) == 5
    payload = {"version": result["version"], "ids": ["1", "2", "2"], "media_analysis": FLAGS}

    def add(**kwargs):
        return client.post(URL + "/add", json=payload | kwargs)

    assert add(ids=["1", "6"]).status_code == 409
    assert add(ids=["1"] * 201).status_code == 422
    assert add(version=uuid4().hex).status_code == 409
    assert add(handle="forged").status_code == 422
    assert len(add().json()["added"]) == 2
    assert add().json() == {"added": [], "skipped": 2}
    assert [row["added"] for row in client.post(URL, json={}).json()["items"]] == [
        True,
        True,
        False,
        False,
        False,
    ]
    with pool.connection() as db:
        sources = db.execute("SELECT * FROM sources").fetchall()
        assert len(sources) == 2
        for row in sources:
            assert row["paused"] and not row["permissions"] and row["basis"] is None
            assert row["rules"]["media_analysis"] == FLAGS
        assert len(db.execute("SELECT * FROM rule_history").fetchall()) == 2
    original = (local.home / catalog.OWNER).read_text()
    (local.home / catalog.OWNER).write_text("another-account")
    assert add(ids=["4"]).status_code == 409
    (local.home / catalog.OWNER).write_text(original)
    tg.fail = errors.FloodWaitError(None, capture=45)
    populate()
    assert client.post(URL, json={"refresh": True}).status_code == 429
    (local.home / telegram_link.MANUAL).unlink()
    assert client.post(URL, json={}).status_code == 409


@pytest.fixture
def populated(directory):
    _, populate = directory
    populate()


def test_select_channels(populated, page, pool):
    page.get_by_role("link", name="Источники").click()
    expect(page.get_by_text("Подключён через командную", exact=False)).to_be_visible()
    opener = page.get_by_role("button", name="Добавить канал")
    page.get_by_label("Тип источника").select_option("synthetic")
    opener.click()
    panel = page.get_by_role("dialog", name="Каналы Telegram")
    search = panel.get_by_role("searchbox")
    expect(search).to_be_focused()
    panel.get_by_role("button", name="Город").click()
    tiles = panel.locator(".channel-tile")
    expect(tiles).to_have_count(2)
    search.fill("@CHANNEL_3")
    expect(tiles).to_have_count(1)
    tiles.first.press("Enter")
    expect(panel.get_by_label("Анализировать текст и подписи")).to_be_checked()
    expect(panel.get_by_label("Сохранять вложения")).not_to_be_checked()
    panel.get_by_label("Сохранять вложения").check()
    panel.get_by_role("button", name="По ссылке").click()
    expect(page.get_by_label("Тип источника")).to_have_value("telegram")
    page.get_by_text("Вернуться к выбору · 1").click()
    expect(panel.get_by_text("Выбрано 1 · лимит 200")).to_be_visible()
    panel.get_by_role("button", name="Новости").click()
    expect(search).to_have_value("")
    panel.get_by_role("checkbox", name="Все доступные каналы папки «Новости»").check()
    expect(panel.get_by_text("Выбрано 4 · лимит 200")).to_be_visible()
    panel.get_by_role("button", name="Убрать Канал 5", exact=False).click()
    expect(panel.get_by_label("Сохранять вложения")).to_be_checked()
    panel.get_by_label("Видео", exact=True).uncheck()

    def during_add(route):
        assert panel.get_by_role(
            "checkbox", name="Все доступные каналы папки «Новости»"
        ).is_disabled()
        route.continue_()

    page.route("**/telegram/catalog/add", during_add)
    panel.get_by_role("button", name="Добавить выбранные · 3").click()
    expect(panel).not_to_be_attached()
    expect(page.get_by_text("Добавлено каналов: 3", exact=False)).to_be_visible()
    with pool.connection() as db:
        rows = db.execute("SELECT * FROM sources WHERE origin='telegram'").fetchall()
        assert {r["external_id"] for r in rows} == {"1", "2", "3"}
        assert all(r["rules"]["media_analysis"] == FLAGS for r in rows)
        assert all("text_openai" in r["permissions"] for r in rows)
        assert all(
            not r["paused"] and "media" in r["permissions"] and "openai" not in r["permissions"]
            for r in rows
        )
    opener.click()
    expect(panel.get_by_text("Уже добавлен")).to_have_count(3)
    expect(panel.get_by_label("Сохранять вложения")).not_to_be_checked()
    panel.get_by_role("button", name="По ссылке").click()
    expect(page.get_by_label("Имя или ссылка")).to_be_focused()
    opener.click()
    panel.press("Escape")
    expect(panel).not_to_be_visible()
    expect(opener).to_be_focused()


def test_failed_writes_require_explicit_retry(directory, client, local, monkeypatch):
    _, populate = directory
    login(client, local)

    def denied(path, text):
        raise OSError

    monkeypatch.setattr(catalog, "seal", denied)
    populate()
    assert not (local.home / catalog.WANTED).exists()
    assert client.post(URL, json={}).status_code == 503
    assert not (local.home / catalog.WANTED).exists()
    assert client.post(URL, json={"refresh": True}).json() == {"loading": True}


def test_large_catalog_and_retry(populated, page):
    page.get_by_role("link", name="Источники").click()
    expect(page.get_by_text("Подключён через командную", exact=False)).to_be_visible()
    folder = {"id": "9", "title": "История"}
    data = {
        "version": uuid4().hex,
        "folders": [folder],
        "items": [
            {
                "external_id": str(i),
                "title": f"История {i}",
                "handle": f"media_{i}",
                "folders": ["9"],
                "added": False,
            }
            for i in range(1, 202)
        ],
    }
    page.route("**" + URL, lambda r: r.fulfill(json=data))
    page.route(
        "**" + URL, lambda r: r.fulfill(status=503, json={"detail": "Повторите загрузку"}), times=1
    )
    page.get_by_role("button", name="Добавить канал").click()
    panel = page.get_by_role("dialog")
    expect(panel.get_by_role("alert")).to_have_text("Повторите загрузку")
    panel.get_by_text("Обновить").click()
    expect(panel.locator(".channel-tile")).to_have_count(80)
    panel.get_by_text("Показать ещё", exact=False).click()
    expect(panel.locator(".channel-tile")).to_have_count(160)
    panel.get_by_role("checkbox", name="Все доступные каналы папки «История»").click()
    expect(panel.get_by_role("alert")).to_contain_text("до 200 каналов")
    expect(panel.get_by_role("button", name="Добавить выбранные")).to_be_disabled()
    panel.get_by_role("searchbox").fill("https://t.me/MEDIA_201")
    expect(panel.locator(".channel-tile")).to_have_count(1)
    panel.locator(".channel-tile").click()
    expect(panel.get_by_role("button", name="Добавить выбранные · 1")).to_be_enabled()


def test_add_by_public_link(populated, page, pool):
    page.get_by_role("link", name="Источники").click()
    page.get_by_role("button", name="По ссылке", exact=True).click()
    page.get_by_label("Имя или ссылка").fill("https://t.me/city_news")
    expect(page.get_by_label("Сохранять вложения")).not_to_be_checked()
    expect(page.get_by_label("Анализировать текст и подписи")).to_be_checked()
    with page.expect_response("**/sources/preview"):
        page.get_by_role("button", name="Проверить канал", exact=True).click()
    with pool.connection() as db:
        db.execute(
            """UPDATE previews SET external_id='555',title='Новости города' WHERE handle='city_news'"""
        )
        assert not db.execute("SELECT id FROM sources WHERE origin='telegram'").fetchone()
    page.get_by_role("button", name="Добавить и включить сбор").click()
    expect(page.get_by_text("Остановить опрос")).to_be_visible()
    with pool.connection() as db:
        row = db.execute("SELECT * FROM sources WHERE origin='telegram'").fetchone()
        assert not row["paused"] and row["permissions"] == [
            "archive",
            "read",
            "model",
            "text_openai",
        ]
        assert row["readers"] == [] and not row["rules"]["save_media"]
