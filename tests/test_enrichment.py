from datetime import date

import httpx
import pytest
from conftest import login
from test_media import photo, upload

from wardata import codecs, provider, vision
from wardata.archive import seed
from wardata.extraction import base, validate
from wardata.worker import step


def drain(pool):
    for _ in range(100):
        if not step(pool):
            return
    pytest.fail("worker did not drain")


def test_contract():
    anchor = date(2025, 5, 24)
    text = (
        "🙂 Анна Орлова открыла выставку вчера. 25 мая 2025 года Иван Орлов не открыл музей. 2022"
    )
    result = base(text, anchor)
    assert result["dates"][0]["start"] == "2025-05-23"
    assert result["dates"][-1]["precision"] == "year"
    assert len(result["events"]) == 2 and result["events"][1]["modality"] == "denied"
    item = {
        "field": "names",
        "quote": "Анна Орлова",
        "start": 2,
        "end": 13,
        "value": "Анна Орлова",
        "modality": "reported",
    }
    facts = validate(
        {
            "facts": [
                item,
                item | {"value": "Ложное имя"},
                item | {"start": 3},
                item | {"command": "erase"},
            ]
        },
        text,
        anchor,
    )
    assert facts["names"] == ["Анна Орлова"] and len(facts["warnings"]) == 3
    with pytest.raises(ValueError):
        validate({"hidden": True}, text, anchor)


def test_corrections(client, pool, local):
    login(client, local)
    with pool.connection() as db:
        pid, _ = seed(db)
    drain(pool)
    post = client.get(f"/v1/posts/{pid}").json()
    assert "Анна Орлова" in post["fields"]["names"]
    url = f"/v1/revisions/{post['revision']}/"
    assert (
        client.post(
            url + "correct",
            json={"field": "names", "value": "Анна Орлова", "replacement": "А. Орлова"},
        ).status_code
        == 200
    )
    assert client.post(url + "reprocess").status_code == 200
    drain(pool)
    assert client.get(f"/v1/posts/{pid}").json()["fields"]["names"] == ["А. Орлова"]
    assert client.get("/v1/telemetry/traces/" + str(post["revision"])).json()


def test_off_still_indexes(pool, local, monkeypatch):
    monkeypatch.setattr(vision, "encode", lambda *_: [0.1] * 512)
    with pool.connection() as db:
        seed(db)
        db.execute(
            """UPDATE sources SET rules='{"media_analysis":{"photo":false,"video":false,"audio":false}}'"""
        )
    upload(pool, photo())
    drain(pool)
    with pool.connection() as db:
        row = db.execute("SELECT phash,visual IS NOT NULL learned FROM assets").fetchone()
        assert row["learned"] and row["phash"]
        assert (
            db.execute("SELECT status FROM jobs WHERE payload->>'stage'='photo'").fetchone()[
                "status"
            ]
            == "skipped_by_rule"
        )


def test_no_embedding_permission(pool):
    with pool.connection() as db:
        seed(db)
        db.execute("UPDATE sources SET permissions='{archive,media,read}'")
    upload(pool, photo())
    drain(pool)
    with pool.connection() as db:
        row = db.execute("SELECT descriptor,visual FROM assets").fetchone()
        assert row["descriptor"] is None and row["visual"] is None


def test_probe_budget_and_cancellation(client, pool, local, monkeypatch):
    login(client, local)
    monkeypatch.setattr(provider, "configured", lambda _: True)
    cfg = {"stage": "photo", "provider": "openai", "model": "gpt-4.1-mini"}
    assert client.put("/v1/models", json=cfg | {"model": "bad"}).status_code == 422
    assert client.put("/v1/models", json=cfg).status_code == 402
    client.put("/v1/models/budget", json={"daily_usd": 1})

    def response(*_):
        return {
            "status": "completed",
            "output": [
                {
                    "content": [
                        {"type": "output_text", "text": '{"ocr":"TEST","description":"photo"}'}
                    ]
                }
            ],
            "usage": {"input_tokens": 20, "output_tokens": 5},
        }

    monkeypatch.setattr(provider, "request", response)
    with pool.connection() as db:
        seed(db)
        sid = db.execute(
            "UPDATE sources SET permissions=array_append(permissions,'openai') RETURNING id"
        ).fetchone()["id"]
    original = client.get("/v1/models").json()["models"]
    try:
        assert client.put("/v1/models", json=cfg).status_code == 200
        upload(pool, photo())

        def disable(*_):
            url = f"/v1/sources/{sid}/rules"
            assert (
                client.put(
                    url,
                    headers={"If-Match": '"1"'},
                    json={"media_analysis": {"photo": False, "video": True, "audio": True}},
                ).status_code
                == 200
            )
            return response()

        monkeypatch.setattr(provider, "request", disable)
        drain(pool)
        with pool.connection() as db:
            assert not db.execute("SELECT id FROM layers WHERE stage='photo'").fetchone()
            assert db.execute("SELECT sum(input_tokens) n FROM usage").fetchone()["n"] == 40
            assert (
                db.execute("SELECT status FROM jobs WHERE payload->>'stage'='photo'").fetchone()[
                    "status"
                ]
                == "skipped_by_rule"
            )

        def timeout(*_):
            raise httpx.ReadTimeout("test")

        monkeypatch.setattr(provider, "request", timeout)
        assert client.put("/v1/models", json=cfg).status_code == 422
    finally:
        with pool.connection() as db:
            db.execute("UPDATE model_versions SET active=false")
            db.execute(
                "UPDATE model_versions SET active=true WHERE id=ANY(%s)",
                ([m["id"] for m in original],),
            )


def test_video_and_audio(tmp_path):
    p = tmp_path / "movie"
    codecs.process(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=160x120:r=8",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440",
        "-t",
        "2",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        "-f",
        "mp4",
        "-y",
        p,
    )
    assert codecs.probe(p)["seconds"] == pytest.approx(2, abs=0.1)
    assert codecs.still(p, 0.5).startswith(b"\xff\xd8")
    assert codecs.speech(p).startswith(b"RIFF")
    with pytest.raises(ValueError):
        codecs.compress(p, tmp_path / "bad", "video", "unknown", 1000)
