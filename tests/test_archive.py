import shutil

import pytest
from conftest import login, port
from psycopg import connect

from wardata.access import Actor
from wardata.archive import Query, search, seed
from wardata.backup import backup, restore
from wardata.local import Local
from wardata.metrics import sample
from wardata.queue import LeaseLost, claim, finish


def test_access_and_search(client, pool, local):
    with pool.connection() as db:
        pid, state = seed(db)
        assert state == "new"
        assert seed(db) == (pid, "duplicate")
        assert db.execute("SELECT '[1,2]'::vector <-> '[1,3]'::vector AS d").fetchone()["d"] == 1
    assert client.post("/v1/search", json={}).status_code == 401
    assert (
        client.post("/v1/search", json={}, headers={"Origin": "http://example.org"}).status_code
        == 403
    )
    login(client, local, "reader")
    assert client.get("/v1/telemetry/series").status_code == 403
    assert client.get("/v1/posts/999999").status_code == 404
    assert client.post("/v1/search", json={"text": "АННА"}).json()["hits"][0]["id"] == pid
    with pool.connection() as db:
        db.execute("UPDATE sources SET readers='{}'")
    assert client.get(f"/v1/posts/{pid}").status_code == 404
    login(client, local)
    assert "Анна" in client.get(f"/v1/posts/{pid}").json()["body"]
    client.post("/v1/logout")
    assert client.get("/v1/me").status_code == 401


def test_metrics(client, pool, local):
    login(client, local)
    assert not client.get("/v1/telemetry/health").json()["fresh"]
    for _ in range(2):
        metrics = sample(pool)
        assert metrics["ram"] <= metrics["capacity"] and metrics["database"] > 0
    points = client.get("/v1/telemetry/series").json()
    assert len(points) == 60 and points[0]["values"] is None and points[-1]["values"]["connections"]
    assert client.get("/v1/telemetry/health").json()["fresh"]
    with pool.connection() as db:
        db.execute("UPDATE monitor.samples SET measured=now()-interval '5 minutes'")
    assert not client.get("/v1/telemetry/health").json()["fresh"]


def test_empty_key(client, local):
    key = local.home / "reader"
    value = key.read_bytes()
    try:
        key.write_bytes(b"")
        assert client.post("/v1/login", json={"role": "reader", "password": ""}).status_code == 503
        with pytest.raises(ValueError):
            local.initialize()
    finally:
        key.write_bytes(value)


def test_quota(pool):
    from fastapi import HTTPException

    with pool.connection() as db:
        with pytest.raises(HTTPException) as error, db.transaction():
            db.execute("UPDATE settings SET quota=100")
            seed(db)
        assert error.value.status_code == 507
        assert not db.execute("SELECT id FROM posts").fetchone()


def test_queue(pool):
    with pool.connection() as db:
        seed(db)
        old = claim(db, ["index"], -1)
    with pool.connection() as db:
        new = claim(db, ["index"])
        assert new["fence"] > old["fence"]
        with pytest.raises(LeaseLost):
            finish(db, old)
        finish(db, new)
        assert claim(db, ["index"]) is None


def test_backup(pool, local, tmp_path):
    with pool.connection() as db:
        seed(db)
        db.execute("UPDATE sources SET readers=array_append(readers,'zarya:former:1')")
    path = tmp_path / "backup"
    backup(local, path)
    copy = Local(tmp_path / "isolated", port())
    with pytest.raises(ValueError, match="журнал"):
        restore(copy, path)
    copy.home.mkdir()
    shutil.copy(local.home / "revocations", copy.home / "revocations")
    try:
        restore(copy, path)
        with connect(**copy.options()) as db:
            assert db.execute("SELECT readers FROM sources").fetchone()["readers"] == ["reader"]
            assert len(search(db, Actor("reader", "reader"), Query())["hits"]) == 1
    finally:
        if (copy.cluster / "postmaster.pid").exists():
            copy.stop()
