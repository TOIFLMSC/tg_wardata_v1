import itertools
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from conftest import login

from wardata.archive import Part, Record, ingest
from wardata.reader import apply_page, read_once, synthetic, telegram_page
from wardata.rules import Import, Rule
from wardata.sources import launch


def create(client, handle="Museum25", flags=None):
    preview = client.post(
        "/v1/sources/preview", json={"handle": handle, "origin": "synthetic"}
    ).json()
    payload = {"preview_id": preview["id"]}
    if flags is not None:
        payload["media_analysis"] = flags
    return client.post("/v1/sources", json=payload)


def test_rules(client, local):
    login(client, local)
    assert (
        client.post(
            "/v1/sources/preview", json={"handle": "t.me/+abcdef", "origin": "telegram"}
        ).status_code
        == 422
    )
    assert create(client, flags={"photo": True}).status_code == 422
    for i, (photo, video, audio) in enumerate(itertools.product([False, True], repeat=3)):
        flags = {"photo": photo, "video": video, "audio": audio}
        source = create(client, "Test" + str(i), flags).json()
        assert source["media_analysis"] == flags
        current = source["effective"]
        assert current["image_index"] == "pending"
        assert (current["video_audio"] == "pending") == (video and audio)
        assert (current["photo"] == "pending") == photo
        url = f"/v1/sources/{source['id']}/rules"
        headers = {"If-Match": client.get(url).headers["etag"]}
        assert (
            client.put(url, headers=headers, json={"interval": 60}).json()["media_analysis"]
            == flags
        )
        assert client.put(url, headers=headers, json={}).status_code == 409
        assert create(client, "Test" + str(i)).status_code == 409


def test_latest_pause_resume(client, pool, local):
    login(client, local)
    src = create(client).json()
    headers = {"Idempotency-Key": "job-1"}
    spec = {"source_id": src["id"], "version": 1, "mode": "latest", "count": 100}
    run = client.post("/v1/imports", headers=headers, json=spec).json()
    assert client.post("/v1/imports", headers=headers, json=spec).json() == run
    assert client.post("/v1/imports", headers=headers, json=spec | {"count": 3}).status_code == 409
    url = f"/v1/imports/{run['id']}"
    assert read_once(pool)
    mid = client.get(url).json()
    assert mid["accepted"] == 25
    paused = client.post(
        url + "/actions", json={"action": "pause", "version": mid["version"]}
    ).json()
    assert not read_once(pool)
    client.post(url + "/actions", json={"action": "resume", "version": paused["version"]})
    for _ in range(3):
        assert read_once(pool)
    final = client.get(url).json()
    assert final["status"] == "done" and final["accepted"] == 100
    with pool.connection() as db:
        keys = {int(r["external_key"]) for r in db.execute("SELECT external_key FROM posts")}
        assert keys == set(range(6, 106))
        assert (
            db.execute(
                "SELECT count(*) n FROM revisions WHERE jsonb_array_length(parts)=3"
            ).fetchone()["n"]
            == 2
        )
        run = launch(db, Import(**spec), "second")
        apply_page(db, run, list(synthetic())[:12], True)
        item = db.execute("SELECT * FROM imports WHERE id=%s", (run["id"],)).fetchone()
        assert item["counts"] == {"duplicate": 12} and item["reason"] == "exhausted"
        assert db.execute("SELECT count(*) n FROM jobs WHERE kind='index'").fetchone()["n"] == 100


def test_dates_and_edits(client, pool, local):
    login(client, local)
    source = create(client).json()
    sid = source["id"]
    spec = Import(source_id=sid, version=1, mode="dates", start="2025-01-01", end="2025-01-31")
    start, end = spec.window()
    assert start == datetime(2024, 12, 31, 21, tzinfo=UTC) and end == datetime(
        2025, 1, 31, 21, tzinfo=UTC
    )
    delta = timedelta(seconds=1)
    records = [
        Record(key=str(i), parts=[Part(id=i, date=d, text="A")])
        for i, d in zip([4, 3, 2, 1], [end, end - delta, start, start - delta], strict=True)
    ]
    assert Rule(exclude=["A"], include=["A"]).decide(records[1]) == "exclude"
    with pool.connection() as db:
        run = launch(db, spec, "jan")
        apply_page(db, run, records[:2], False)
        ingest(db, sid, Record(key="5", parts=[Part(id=5, date=end + delta)]))
        run = db.execute("SELECT * FROM imports WHERE id=%s", (run["id"],)).fetchone()
        apply_page(db, run, records[1:], True)
        assert {r["external_key"] for r in db.execute("SELECT * FROM posts")} == {"2", "3", "5"}
        for n, text in enumerate(["B", "A"]):
            part = Part(id=3, date=end - delta, text=text, edited=end + delta * n)
            assert ingest(db, sid, Record(key="3", parts=[part]))[1] == "edited"
        assert ingest(db, sid, records[1])[1] == "stale"
        assert db.execute("SELECT count(*) n FROM revisions").fetchone()["n"] == 5


def test_telegram_boundary(monkeypatch):
    from wardata import reader

    monkeypatch.setattr(reader, "channel", lambda *_: None)

    def messages(*a, **kw):
        for i in [8, 7, 6, 5, 4, 3]:
            yield SimpleNamespace(
                id=i,
                action=None,
                grouped_id=1 if i in [7, 6, 5] else None,
                noforwards=False,
                photo=None,
                document=None,
                raw_text="note",
                fwd_from=None,
                date=datetime.now(UTC),
                edit_date=None,
            )

    records, done = telegram_page(
        SimpleNamespace(iter_messages=messages), {"handle": "demo", "external_id": "123"}, 0, 2
    )
    assert not done and [len(r.parts) for r in records] == [1, 3]


def test_revoke_backup(client, local, pool, tmp_path):
    import shutil

    from conftest import port
    from fastapi.testclient import TestClient

    from wardata.api import create_app
    from wardata.backup import backup, restore
    from wardata.local import Local

    login(client, local)
    one = create(client, "one_demo").json()
    two = create(client, "two_demo").json()
    with pool.connection() as db:
        for src in (one, two):
            ingest(db, src["id"], next(synthetic()))
    backup(local, tmp_path / "copy")
    url = f"/v1/sources/{one['id']}/actions"
    assert client.post(url, json={"action": "revoke"}).status_code == 409
    assert (
        client.post(url, json={"action": "revoke", "confirm": f"{one['id']}/1"}).status_code == 200
    )
    restored = Local(tmp_path / "restored", port())
    restored.home.mkdir()
    journal = restored.home / "revocations"
    shutil.copy(local.home / "revocations", journal)
    try:
        restore(restored, tmp_path / "copy")
        with TestClient(
            create_app(restored, False), base_url="http://127.0.0.1", headers={"X-WarData": "1"}
        ) as other:
            login(other, restored)
            hits = other.post("/v1/search", json={}).json()["hits"]
            assert [r["source_id"] for r in hits] == [two["id"]]
            original = journal.read_text("ascii")
            journal.write_text(original.replace("one_demo", "two_demo"), encoding="ascii")
            assert other.post("/v1/search", json={}).status_code == 503
            journal.write_bytes(b"")
            assert other.post("/v1/search", json={}).status_code == 503
    finally:
        if (restored.cluster / "postmaster.pid").exists():
            restored.stop()
