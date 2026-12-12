from datetime import UTC, datetime, timedelta
from time import perf_counter

from conftest import login
from test_enrichment import drain
from test_media import photo, upload

from wardata.archive import Part, Record, ingest, seed


def publish(db, sid, i, text, v=0):
    day = datetime(2025, 5, 23, 10, tzinfo=UTC)
    return ingest(
        db,
        sid,
        Record(
            key=str(i), parts=[Part(id=i, date=day, text=text, edited=day + timedelta(seconds=v))]
        ),
    )[0]


def test_snapshot(pool, client, local):
    login(client, local)
    with pool.connection() as db:
        seed(db)
        sid = db.execute("SELECT id FROM sources").fetchone()["id"]
        ids = [publish(db, sid, i, "Летопись") for i in range(2, 103)]
    url = "/v1/selections"
    request = {"match": {"fields": ["body"], "text": "летопись"}, "page_size": 10}
    headers = {"Idempotency-Key": "sample"}
    response = client.post(url, json=request, headers=headers)
    assert response.status_code == 202, response.text
    result = response.json()
    assert result["counts"] == {
        "scope": 102,
        "yes": 101,
        "no": 1,
        "uncertain": 0,
        "pending": 0,
        "error": 0,
    }
    assert client.post(url, json=request, headers=headers).json() == result
    assert client.post(url, json={}, headers=headers).status_code == 409
    url = result["url"]
    page = client.get(url + "/items").json()
    seen = page["items"]
    with pool.connection() as db:
        publish(db, sid, 2, "замена", 1)
        publish(db, sid, 2, "Летопись", 2)
        publish(db, sid, 999, "Летопись")
        current = db.execute("SELECT current_revision FROM posts WHERE id=%s", (ids[0],)).fetchone()
    pages = 1
    while page["next_cursor"]:
        nxt = url + "/items?cursor=" + page["next_cursor"]
        assert client.get(nxt + "0").status_code == 409
        page = client.get(nxt).json()
        assert client.get(nxt).json() == page
        pages += 1
        seen.extend(page["items"])
    assert pages == 11 and [s["post_id"] for s in seen] == list(reversed(ids))
    assert seen[-1]["revision"] != current["current_revision"]
    assert client.get(url + "/items/101").json()["body"] == "Летопись"
    login(client, local, "reader")
    assert client.get(url).status_code == 404
    login(client, local)
    with pool.connection() as db:
        db.execute("UPDATE selections SET expires_at=now()")
    assert client.get(url).status_code == 410


def test_lexical_and_event(pool, client, local):
    login(client, local)
    with pool.connection() as db:
        pid, _ = seed(db)
        sid = db.execute("SELECT id FROM sources").fetchone()["id"]
        other = publish(db, sid, 2, "Иван Орлов не открыл театр 23 мая 2024 года.")
    drain(pool)

    def hits(text, scope=None, **match):
        r = client.post(
            "/v1/search", json={"match": dict(text=text, **match), "scope": scope or {}}
        )
        assert r.status_code == 200, r.text
        return {row["id"] for row in r.json()["hits"]}

    assert hits("экспозиция") == {pid}
    assert hits("выставки") == {pid}
    assert hits("Орлва", fields=["names"]) == {pid, other}
    assert hits("Орлов", kind="exact", fields=["names"]) == {other}
    assert hits("Orlova") == {pid}
    assert hits("Орлов", modality="denied") == {other}
    scope = {"dates": [{"from": "2025-05-23", "until": "2025-05-24"}]}
    assert hits("", scope) == {other}
    assert hits("Анна", dict(scope, date_field="event"), same_event=True) == {pid}
    match = {"text": "Анна", "same_event": True, "modality": "reported"}
    event_scope = dict(scope, date_field="event")
    response = client.post("/v1/search", json={"match": match, "scope": event_scope})
    event = response.json()["hits"][0]["matched"][0]["event"]
    assert event["modality"] == "reported" and event["dates"][0]["start"] == "2025-05-23"
    assert not hits("Анна", event_scope, same_event=True, modality="planned")
    assert not hits("несуществующий")
    assert (
        client.post(
            "/v1/search", json={"match": {"kind": "contextual", "text": "показ картин"}}
        ).status_code
        == 422
    )


def test_samples(pool, client, local):
    login(client, local)
    a, b = upload(pool, photo(), 2)
    r = client.post("/v1/similar", files={"sample": ("example.jpg", photo(), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["hits"][0]["matched"][0]["via"] == "sha256"
    assert (
        client.post("/v1/similar", data={"asset_id": a["id"]}).json()["hits"][0]["asset_id"]
        == b["id"]
    )


def test_labeled_queries(pool, client, local):
    login(client, local)
    cases = []
    with pool.connection() as db:
        seed(db)
        sid = db.execute("SELECT id FROM sources").fetchone()["id"]
        for i, word in enumerate(
            [
                "театр",
                "музей",
                "музыка",
                "олимпиада",
                "наука",
                "school",
                "library",
                "concert",
                "weather",
                "transport",
            ]
        ):
            cities = [
                "Казань",
                "Омск",
                "Владивосток",
                "Москва",
                "Калуга",
                "Владимир",
                "Архангельск",
                "Хабаровск",
                "Рязань",
                "Ярославль",
            ]
            for j, city in enumerate(cities):
                pid = publish(db, sid, 2 + i * 10 + j, f"{city} · {word}. Программа на лето.")
                ask = [
                    "Казан",
                    "Omsk",
                    "Владивосток",
                    "Москва",
                    "Калуга",
                    "Vladimir",
                    "Архангльск",
                    "Хабровск",
                    "Рязан",
                    "Ярославль",
                ]
                cases.append((f"{word.upper()} {ask[j]}", pid))
    durations = []
    for text, expected in cases:
        start = perf_counter()
        r = client.post("/v1/search", json={"match": {"text": text}, "limit": 10})
        assert [x["id"] for x in r.json()["hits"]] == [expected]
        durations.append(round(1000 * (perf_counter() - start), 2))
    print("search (ms)", [sorted(durations)[i] for i in (49, 94, 98)])


def test_partial_album_and_mentioned():
    from wardata.retrieval import Query, evaluate

    row = {
        "fields": {
            "layers": [{"stage": "photo", "state": "ready"}, {"stage": "photo", "state": "failed"}]
        },
        "parts": [{"media": {"kind": "photo"}}] * 2,
    }
    q = Query(match={"text": "вывеска", "fields": ["ocr"]})
    assert evaluate(row, q, [{"вывеска"}])[0] == "uncertain"
    row["fields"].update(
        events=[{"modality": "reported"}],
        dates=[{"precision": "day", "start": "2024-01-01", "end_exclusive": "2024-01-02"}],
    )
    q = Query(
        scope={"date_field": "mentioned", "dates": [{"from": "2026-01-01", "until": "2026-01-02"}]},
        match={"modality": "reported"},
    )
    assert evaluate(row, q, [])[0] == "no"


def test_hidden_mid_read(pool, client, local):
    login(client, local, "reader")
    with pool.connection() as db:
        seed(db)
    url = client.post("/v1/selections", json={}, headers={"Idempotency-Key": "hidden"}).json()[
        "url"
    ]
    with pool.connection() as db:
        db.execute("UPDATE posts SET hidden=true")
    assert client.get(url + "/items").status_code == 403
