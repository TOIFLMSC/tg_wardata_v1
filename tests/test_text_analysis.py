import json
from decimal import Decimal

from playwright.sync_api import expect
from test_collection import create, post

from wardata import provider, worker
from wardata.archive import ingest
from wardata.reader import apply_page
from wardata.rules import Import, Rule, update_rules
from wardata.sources import get_source, launch


def test_text_scope(client, pool, local):
    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        db.execute(
            """UPDATE model_versions SET provider='openai' WHERE stage IN ('text','photo','embedding')"""
        )
        run = launch(db, Import(source_id=sid, version=1, mode="latest"), "old")
        update_rules(db, get_source(db, sid), Rule(text_analysis=True, save_media=True))
        apply_page(db, run, [post(1, "прежняя версия")], True)
        assert not db.execute("SELECT id FROM jobs WHERE kind='enrich'").fetchone()
        ingest(db, sid, post(2, "только подпись"))
        ingest(db, sid, post(3, "\n\t "))
        pending = """SELECT payload->>'stage' stage FROM jobs WHERE kind='enrich'
            AND status='pending' AND payload->>'stage' IN ('text','photo','embedding')"""
        assert db.execute(pending).fetchall() == [{"stage": "text"}]
        update_rules(db, get_source(db, sid), Rule(text_analysis=False, send_openai=True))
        assert not db.execute(pending).fetchone()
        ingest(db, sid, post(4, "фото"))
        assert {r["stage"] for r in db.execute(pending)} == {"photo", "embedding"}
        db.rollback()


def test_text_worker(client, pool, local, monkeypatch):
    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        update_rules(db, get_source(db, sid), Rule(text_analysis=True))
        db.execute("UPDATE settings SET daily_usd=1")
        ingest(db, sid, post(2, "Игорь открыл музей"))
        db.execute("""WITH m AS (INSERT INTO model_versions(stage,provider,model,config,active)
            VALUES('text','openai','gpt-6-luna','{}',false) RETURNING id)
            UPDATE jobs SET payload=jsonb_set(payload,'{model}',to_jsonb(m.id))
            FROM m WHERE payload->>'stage'='text'""")
    seen = []

    def fake(local, cfg, text, images, audio):
        seen.append((cfg.model, text, images, audio))
        facts = [{"field": "topics", "value": "Культура", "modality": "reported", "quote": text}]
        return {
            "_source": text,
            "status": "completed",
            "usage": {"input_tokens": 100, "output_tokens": 30},
            "output": [
                {"content": [{"type": "output_text", "text": json.dumps({"facts": facts})}]}
            ],
        }

    monkeypatch.setattr(provider, "request", fake)
    while worker.step(pool):
        pass
    assert seen == [("gpt-6-luna", "Игорь открыл музей", (), None)]
    with pool.connection() as db:
        assert db.execute("SELECT result FROM layers WHERE stage='text'").fetchone()["result"][
            "topics"
        ] == ["Культура"]
        assert not db.execute("SELECT id FROM assets").fetchone()
        assert db.execute("SELECT amount FROM usage").fetchone()["amount"] == Decimal("0.000025")


def test_cache_charge(pool):
    with pool.connection() as db:
        db.execute("UPDATE settings SET daily_usd=1")
        for model, expected in [("gpt-6-luna", "0.000019"), ("gpt-6.1-terra", "0.000189")]:
            cfg = provider.Config(stage="text", model=model, provider="openai")
            uid = provider.reserve(db, cfg, None, None, 1, "", [], 0)
            provider.usage(
                db,
                uid,
                cfg,
                {
                    "usage": {
                        "input_tokens": 100,
                        "output_tokens": 20,
                        "input_tokens_details": {"cached_tokens": 20, "cache_write_tokens": 32},
                    }
                },
                "ready",
            )
            assert db.execute("SELECT amount FROM usage WHERE id=%s", (uid,)).fetchone()[
                "amount"
            ] == Decimal(expected)


def test_budget(page):
    page.get_by_role("link", name="Модели").click()
    page.get_by_label("Дневной бюджет в долларах").fill("1")
    page.get_by_text("Сохранить бюджет").click()
    expect(page.get_by_text("Осталось на сегодня", exact=False)).to_contain_text("из $ 1")
    page.get_by_text("Текст · basic", exact=False).click()
    select = page.get_by_label("Провайдер и модель").filter(visible=True)
    for model in ["gpt-6-luna", "gpt-6.1-terra"]:
        select.select_option(model)
        expect(select).to_have_value(model)


def test_old_client_roundtrip(client, pool, local):
    from conftest import login

    login(client, local)
    with pool.connection() as db:
        sid = db.execute("""INSERT INTO sources(origin,handle,external_id,title)
            VALUES('telegram','city_news','123','Новости города') RETURNING id""").fetchone()["id"]
    url = f"/v1/sources/{sid}"
    state = client.get(url + "/rules").json()
    response = client.post(
        url + "/actions",
        json={"action": "activate", "version": state["version"], "rules": state["rules"]},
    )
    assert response.status_code == 200
    assert client.get(url + "/rules").json()["permissions"] == ["archive", "read"]


def test_trial_date_suffix():
    from tools.text_trial import CASES, score

    matched = score(
        CASES[0],
        {
            "events": [],
            "terms": [],
            "topics": [],
            "names": [],
            "dates": [{"raw": "23 мая 2025"}],
            "warnings": [],
            "evidence": [],
        },
    )
    assert matched["dates"] == 1 and not matched["dates_extra"]


def test_unavailable_key(client, pool, local, monkeypatch):
    from fastapi import HTTPException

    def missing(_):
        raise HTTPException(503, "key unavailable")

    monkeypatch.setattr(provider, "key", missing)
    sid = create(client, pool, local)["id"]
    with pool.connection() as db:
        update_rules(db, get_source(db, sid), Rule(text_analysis=True))
        db.execute("UPDATE settings SET daily_usd=1")
        ingest(db, sid, post(2, "локальный поиск"))
        db.execute("""WITH m AS (INSERT INTO model_versions(stage,provider,model,config,active)
            VALUES('text','openai','gpt-6-luna','{}',false) RETURNING id)
            UPDATE jobs SET payload=jsonb_set(payload,'{model}',to_jsonb(m.id))
            FROM m WHERE payload->>'stage'='text'""")
    while worker.step(pool):
        pass
    with pool.connection() as db:
        assert not db.execute("SELECT id FROM usage WHERE coalesce(amount,estimate)>0").fetchone()
        assert db.execute("SELECT body FROM revisions").fetchone()["body"] == "локальный поиск"
