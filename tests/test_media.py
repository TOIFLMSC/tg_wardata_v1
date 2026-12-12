import io
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from conftest import login, port
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from wardata.api import create_app
from wardata.archive import Part, Record, ingest, seed
from wardata.backup import backup, restore
from wardata.local import Local
from wardata.media import receive, temporary
from wardata.storage import candidates, forecast, remove_pending


def photo():
    im = Image.new("RGB", (640, 360), "darkgreen")
    ImageDraw.Draw(im).rectangle((220, 80, 480, 250), fill="white")
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    return buf.getvalue()


def upload(pool, raw, n=1, kind="photo"):
    with pool.connection() as db:
        seed(db)
        sid = db.execute("SELECT id FROM sources").fetchone()["id"]
        for i in range(n):
            ingest(
                db,
                sid,
                Record(
                    key=f"photo{i}",
                    parts=[
                        Part(
                            id=i + 2,
                            date=datetime.now(UTC),
                            text="Белый квадрат",
                            media={"kind": kind, "size": len(raw)},
                        )
                    ],
                ),
            )

    def fetch(_):
        return receive(pool, fixture=lambda j: [raw[:100], raw[100:]])

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert all(workers.map(fetch, range(n)))
    with pool.connection() as db:
        return db.execute("SELECT * FROM assets ORDER BY id").fetchall()


def test_media_range_and_pins(client, local, pool):
    raw = photo()
    one, two = upload(pool, raw, 2)
    assert one["original"] == two["original"] and one["thumb"] and one["phash"]
    url = f"/v1/assets/{one['id']}"
    assert client.get(url).status_code == 401
    login(client, local)
    assert client.get(url).content == raw
    assert client.get(url + "?thumbnail=true").headers["content-type"] == "image/jpeg"
    r = client.get(url, headers={"Range": "bytes=10-40"})
    assert r.status_code == 206 and r.content == raw[10:41]
    assert client.get(url, headers={"Range": "bytes=5000000-"}).status_code == 416
    info = client.get("/v1/storage").json()
    assert info["files"] == len(raw) == info["dedup"]
    assert info["reserved"] == 0 and info["forecast"] is None
    assert client.put(url + "/pin", json={"pinned": True}).status_code == 200
    with pool.connection() as db:
        db.execute("UPDATE assets SET compression='unsupported',received=now()-interval '10 days'")
        db.execute("UPDATE blobs SET received=now()-interval '10 days'")
        db.execute("UPDATE jobs SET status='ready',finished_at=now()")
        assert candidates(db) == []
    client.put(url + "/pin", json={"pinned": False})
    p = client.post("/v1/maintenance/preview", json={"quota": 20000000000, "cleanup": False}).json()
    assert p["eligible"] == 1 and p["bytes"] == len(raw)
    assert client.post("/v1/maintenance/confirm", json={"id": p["id"]}).status_code == 200
    assert client.post("/v1/maintenance/confirm", json={"id": p["id"]}).status_code == 409
    with pool.connection() as db:
        db.execute("UPDATE blobs SET state='pending_delete'")
        remove_pending(db)
        remove_pending(db)
    assert client.get(url).status_code == 410
    assert client.get(url + "?thumbnail=true").status_code == 200
    assert client.put(url + "/pin", json={"pinned": True}).status_code == 409
    assert len(client.post("/v1/search", json={"text": "квадрат"}).json()["hits"]) == 2


def test_broken_media(pool):
    item = upload(pool, b"not a jpeg")[0]
    assert item["reason"] == "decode_failed" and item["original"]


def test_reservations(pool):
    from fastapi import HTTPException

    with (
        temporary(pool, 500_000_000),
        pytest.raises(HTTPException),
        temporary(pool, 19_500_000_000),
    ):
        pytest.fail("overcommitted")


def test_media_restore(pool, local, tmp_path):
    raw = photo()
    asset = upload(pool, raw)[0]
    backup(local, tmp_path / "copy")
    copy = Local(tmp_path / "restored", port())
    copy.home.mkdir()
    shutil.copy(local.home / "revocations", copy.home / "revocations")
    try:
        restore(copy, tmp_path / "copy")
        with TestClient(
            create_app(copy, False), base_url="http://127.0.0.1", headers={"X-WarData": "1"}
        ) as other:
            login(other, copy)
            assert other.get(f"/v1/assets/{asset['id']}").content == raw
    finally:
        if (copy.cluster / "postmaster.pid").exists():
            copy.stop()


def test_forecast():
    f = forecast(2400, 3000, 5, 19)
    assert (f["projected"], f["cleanup_days"], f["full_days"]) == (2495, 60, 120)
    assert forecast(2400, 3000, 5, 365)["deficit"] == 1225
    assert forecast(2400, 3000, 5, 19, 200, 20)["projected"] == 2695
    assert forecast(400, 3000, 0, 0)["full_days"] is None
