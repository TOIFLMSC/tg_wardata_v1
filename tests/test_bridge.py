import hashlib
import hmac
import json
import time

from conftest import login

from wardata.archive import seed
from wardata.metrics import sample


def test_recipient_binding(client, pool, local):
    login(client, local)
    with pool.connection() as db:
        seed(db)
        sid = db.execute("SELECT id FROM sources").fetchone()["id"]

    def request(method, path, who="a" * 32, obj=None, age=0):
        payload = json.dumps(obj).encode() if obj is not None else b""
        stamp = str(int(time.time()) - age)
        message = "\n".join(
            ("brief.v1", who, "1", stamp, method, path, "key", hashlib.sha256(payload).hexdigest())
        )
        mac = hmac.digest((local.home / "bridge").read_bytes(), message.encode(), "sha256").hex()
        return client.request(
            method,
            path,
            content=payload,
            headers={
                "X-WarData-Proof": f"{who}.1.{stamp}.{mac}",
                "Authorization": "Bearer " + (local.home / "service").read_text(),
                "Content-Type": "application/json",
                "Idempotency-Key": "key",
            },
        )

    assert request("GET", "/v1/years").status_code == 403
    target = f"/v1/sources/{sid}/audience"
    for letter in "ab":
        assert client.post(
            target, json={"audience_id": letter * 32, "version": 1, "enable": True}
        ).is_success
    assert request("GET", "/v1/years").json() == [2025]
    assert request("GET", "/v1/years", age=90).status_code == 401
    assert request("GET", "/v1/telemetry/series").status_code == 403
    url = request("POST", "/v1/selections", obj={}).json()["url"]
    assert request("GET", url, "b" * 32).status_code == 404
    assert sample(pool)["unconfirmed"] == 1
    assert request("POST", url + "/ack", obj={"ordinals": [1]}).status_code == 409
    assert request("GET", url + "/items").json()["items"][0]["ordinal"] == 1
    assert request("POST", url + "/ack", obj={"ordinals": [1]}).is_success
    assert sample(pool)["unconfirmed"] == 0
    with pool.connection() as db:
        db.execute("UPDATE posts SET removed_at=now()")
    assert request("GET", url).status_code == 410
    assert client.post(
        target, json={"audience_id": "a" * 32, "version": 1, "enable": False}
    ).is_success
    assert request("GET", url).status_code == 403


def test_ranked_snapshot(client, pool, local):
    from test_search import publish

    login(client, local)
    with pool.connection() as db:
        seed(db)
        sid = db.execute("SELECT id FROM sources").fetchone()["id"]
        for i in range(2, 20):
            publish(db, sid, i, "Театральная афиша")
    run = client.post(
        "/v1/selections",
        json={"mode": "ranked", "limit": 4, "text": "афиша"},
        headers={"Idempotency-Key": "top"},
    ).json()
    assert run["coverage"]["mode"] == "ranked" and run["counts"]["yes"] == 4


def test_years_by_date_field(client, local, pool):
    from test_enrichment import drain

    login(client, local)
    with pool.connection() as db:
        seed(db)
        db.execute("UPDATE posts SET published_at='2026-03-01 10:00+00'")
    drain(pool)
    assert client.get("/v1/years").json() == [2026]
    for field in ("event", "mentioned"):
        assert client.get("/v1/years?date_field=" + field).json() == [2025]


def test_matching_ocr_in_excerpt():
    from wardata.selections import excerpt

    row = {
        "matched": [{"field": "ocr", "value": "выставка"}],
        "body": "",
        "fields": {"ocr": [{"text": "x" * 1500 + " Выставка"}]},
    }
    text, short = excerpt(row)
    assert short and "Выставка" in text
