from datetime import UTC, datetime

from conftest import login
from playwright.sync_api import expect

from wardata.archive import Part, Record, ingest
from wardata.pipeline import project
from wardata.reader import apply_page, schedule
from wardata.rules import Import, Rule, update_rules
from wardata.sources import get_source, launch


def create(client, pool, local):
    login(client, local)
    with pool.connection() as db:
        token = db.execute("""INSERT INTO previews(origin,handle,external_id,title)
            VALUES('telegram','city_news','123','Новости города') RETURNING id""").fetchone()["id"]
    response = client.post("/v1/sources", json={"preview_id": str(token), "start": True})
    assert response.status_code == 200, response.text
    return response.json()


def post(i, text, photo=True):
    media = {"kind": "photo", "remote": str(100 + i), "size": 125} if photo else None
    return Record(
        key=f"m{i}",
        parts=[Part(id=i, date=datetime(2025, 1, i, tzinfo=UTC), text=text, media=media)],
    )


def test_local_archive(client, pool, local):
    channel = create(client, pool, local)
    sid = channel["id"]
    assert channel["permissions"] == ["archive", "read"]
    assert not channel["paused"] and not channel["readers"] and not channel["basis"]
    caption = post(2, "выставка")
    with pool.connection() as db:
        schedule(db, ["telegram"])
        assert db.execute("SELECT mode FROM imports").fetchone()["mode"] == "live"
        run = launch(db, Import(source_id=sid, version=1, mode="latest"), "history")
        apply_page(db, run, [post(3, "   "), caption, post(1, "музей", False)], True)
        rows = db.execute("SELECT id,body,parts FROM revisions ORDER BY id").fetchall()
        assert [r["body"] for r in rows] == ["выставка", "музей"]
        assert rows[0]["parts"][0]["media"] == {"kind": "photo", "omitted": True}
        assert not db.execute("SELECT id FROM assets").fetchone()
        assert {j["kind"] for j in db.execute("SELECT kind FROM jobs")} == {"index"}
        project(db, rows[0]["id"])
    found = client.post("/v1/search", json={"match": {"fields": ["caption"], "text": "выставка"}})
    assert found.status_code == 200 and len(found.json()["hits"]) == 1, found.text
    with pool.connection() as db:
        update_rules(db, get_source(db, sid), Rule(save_media=True))
        assert ingest(db, sid, caption)[1] == "duplicate"
        assert ingest(db, sid, caption, "latest")[1] == "edited"
        assert db.execute("SELECT id FROM assets").fetchone()
        assert db.execute(
            "SELECT id FROM jobs WHERE kind='download' AND status='pending'"
        ).fetchone()
        assert "openai" not in get_source(db, sid)["permissions"]
        update_rules(db, get_source(db, sid), Rule(save_media=False))
        assert ingest(db, sid, caption)[1] == "duplicate"
        update_rules(db, get_source(db, sid), Rule(save_media=True))
        assert not db.execute(
            "SELECT id FROM jobs WHERE kind='download' AND status='pending'"
        ).fetchone()

        assert ingest(db, sid, caption)[1] == "duplicate"
        assert ingest(db, sid, caption, "latest")[1] == "edited"
        assert db.execute(
            "SELECT id FROM jobs WHERE kind='download' AND status='pending'"
        ).fetchone()


def test_no_retroactive_external_processing(client, pool, local):
    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        # Temporary model labels only. No worker, API key or provider request.
        db.execute("UPDATE model_versions SET provider='openai' WHERE stage IN ('photo','text')")
        update_rules(db, get_source(db, sid), Rule(save_media=True))
        run = launch(db, Import(source_id=sid, version=2, mode="latest"), "local")
        update_rules(db, get_source(db, sid), Rule(send_openai=True, zarya=True))
        apply_page(db, run, [post(1, "январь")], True)
        pending = """SELECT payload->>'stage' AS stage FROM jobs WHERE status='pending'
            AND payload->>'stage' IN ('text','photo')"""
        assert not db.execute(pending).fetchone()
        ingest(db, sid, post(2, "февраль"))
        assert {r["stage"] for r in db.execute(pending)} == {"photo", "text"}
        update_rules(db, get_source(db, sid), Rule(send_openai=False))
        assert not get_source(db, sid)["rules"]["zarya"]
        update_rules(db, get_source(db, sid), Rule(send_openai=True))
        assert not db.execute(pending).fetchone()
        db.rollback()


def test_existing_channel(page, pool):
    with pool.connection() as db:
        db.execute("""INSERT INTO sources(origin,handle,external_id,title)
            VALUES('telegram','city_news','123','Новости города')""")
    page.get_by_role("link", name="Источники").click()
    page.get_by_role("button", name="Новости города", exact=False).click()
    expect(page.get_by_text("Зарегистрировать допуск")).to_have_count(0)
    start = page.get_by_role("button", name="Включить сбор", exact=True)
    expect(start).to_be_visible()
    text = page.get_by_label("Анализировать текст и подписи")
    expect(text).to_be_checked()
    interval = page.get_by_label("Опрос, секунд")
    interval.fill("10")
    start.click()
    expect(interval).to_be_focused()
    interval.fill("600")
    page.get_by_text("Сохранить правила").click()
    expect(page.get_by_text("Правила № 2", exact=False)).to_be_visible()
    with pool.connection() as db:
        schedule(db, ["telegram"])
        assert not db.execute("SELECT id FROM imports").fetchone()
        assert db.execute("SELECT paused FROM sources WHERE origin='telegram'").fetchone()["paused"]
    page.get_by_label("Исключить из сбора", exact=False).fill("реклама")
    start.click()
    expect(page.get_by_text("Остановить опрос")).to_be_visible()
    with pool.connection() as db:
        row = db.execute("SELECT * FROM sources WHERE origin='telegram'").fetchone()
        assert not row["paused"] and row["permissions"] == [
            "archive",
            "read",
            "model",
            "text_openai",
        ]
        assert row["rules"]["interval"] == 600 and row["rules"]["exclude"] == ["реклама"]
    page.get_by_text("Остановить опрос").click()
    expect(page.get_by_text("Включить опрос")).to_be_visible()
    text.uncheck()
    page.get_by_label("Сохранять вложения").check()
    page.locator("fieldset.media-settings").get_by_label("Видео", exact=True).uncheck()
    page.get_by_text("Сохранить правила").click()
    expect(page.get_by_text("Правила № 4", exact=False)).to_be_visible()
    with pool.connection() as db:
        row = db.execute("SELECT * FROM sources WHERE origin='telegram'").fetchone()
        assert (
            row["paused"] and "media" in row["permissions"] and "openai" not in row["permissions"]
        )
        assert "text_openai" not in row["permissions"]
        assert row["rules"]["media_analysis"] == {"photo": True, "video": False, "audio": True}
        assert not db.execute(
            "SELECT managed_collection FROM sources WHERE origin='synthetic'"
        ).fetchone()["managed_collection"]


def test_legacy_scope(client, pool, local):
    login(client, local)
    with pool.connection() as db:
        sid = db.execute("""INSERT INTO sources(origin,handle,external_id,title,permissions)
            VALUES('telegram','city_news','123','Новости города','{archive,read}') RETURNING id""").fetchone()[
            "id"
        ]
        for _ in range(2):
            update_rules(db, get_source(db, sid), Rule(save_media=True, send_openai=True))
        assert get_source(db, sid)["permissions"] == ["archive", "read"]
    action = f"/v1/sources/{sid}/actions"
    assert client.post(action, json={"action": "activate", "version": 3}).status_code == 409


def test_video_preview_without_analysis(client, pool, local):
    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        db.execute(
            "UPDATE model_versions SET provider='openai',model='gpt-4.1' WHERE stage='video'"
        )
        update_rules(
            db,
            get_source(db, sid),
            Rule(save_media=True, media_analysis={"photo": True, "video": False, "audio": True}),
        )
        record = post(1, "ролик")
        record.parts[0].media["kind"] = "video"
        ingest(db, sid, record)
        pending = {
            r["stage"]
            for r in db.execute(
                """SELECT payload->>'stage' stage FROM jobs WHERE kind='enrich' AND status='pending'"""
            )
        }
        assert pending == {"preview", "compress"}
        db.rollback()


def test_timeout_during_disable(client, pool, local, monkeypatch):
    import httpx

    from wardata import provider, worker

    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        db.execute("UPDATE settings SET daily_usd=1")
        update_rules(db, get_source(db, sid), Rule(send_openai=True))
        ingest(db, sid, post(1, "синтетический текст", False))
        db.execute("""WITH m AS (INSERT INTO model_versions(stage,provider,model,config,active)
            VALUES('text','openai','gpt-5.4-nano','{}',false) RETURNING id)
            UPDATE jobs SET payload=jsonb_set(payload,'{model}',to_jsonb(m.id))
            FROM m WHERE payload->>'stage'='text'""")

    def timeout(*_args, **_kwargs):
        with pool.connection() as db:
            update_rules(db, get_source(db, sid), Rule(send_openai=False))
        raise httpx.ReadTimeout("synthetic")

    monkeypatch.setattr(provider, "request", timeout)
    while worker.step(pool):
        pass
    with pool.connection() as db:
        row = db.execute(
            """SELECT j.status,j.id,a.finished,u.status AS charge FROM jobs j JOIN attempts a ON a.job_id=j.id JOIN usage u ON u.job=j.id"""
        ).fetchone()
        assert (
            row and row["status"] == "reconcile" and row["charge"] == "unknown" and row["finished"]
        )
    assert (
        client.post(f"/v1/jobs/{row['id']}/reconcile", json={"confirmed": True}).status_code == 200
    )


def test_caption_removed(client, pool, local):
    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        ingest(db, sid, post(1, "первая подпись"))
        empty = post(1, "")
        empty.parts[0].edited = datetime(2025, 2, 1, tzinfo=UTC)
        run = launch(db, Import(source_id=sid, version=1, mode="latest"), "edits")
        apply_page(db, run, [empty], True)
        assert (
            db.execute(
                "SELECT body FROM revisions r JOIN posts p ON p.current_revision=r.id"
            ).fetchone()["body"]
            == ""
        )
        assert db.execute("SELECT count(*) n FROM revisions").fetchone()["n"] == 2
