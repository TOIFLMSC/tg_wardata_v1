from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from wardata.archive import ingest
from wardata.reader import Unavailable, channel, mark_removed, read_once, synthetic
from wardata.rules import Import
from wardata.sources import launch


def test_empty_first_poll_and_late_album(pool):
    from wardata.archive import Part, Record
    from wardata.reader import apply_page

    with pool.connection() as db:
        sid = db.execute("""INSERT INTO sources(origin,external_id,title,permissions,paused)
        VALUES('synthetic','test','Test','{read,archive}',false) RETURNING id""").fetchone()["id"]
        spec = Import(source_id=sid, mode="live", version=1)
        apply_page(db, launch(db, spec, "first"), [], True)
        rows = list(synthetic())[:25]
        apply_page(db, launch(db, spec, "next"), rows, True)
        assert db.execute("SELECT count(*) n FROM posts").fetchone()["n"] == 25
        first = rows[0]
        extra = Part(id=1051, date=first.parts[0].date, text="Вторая часть")
        assert ingest(db, sid, Record(key=first.key, parts=[*first.parts, extra]))[1] == "edited"


def test_public_access(monkeypatch):
    from wardata.reader import types

    class Channel:
        broadcast = True
        restricted = False
        noforwards = False
        username = "museum"
        id = 1

    monkeypatch.setattr(types, "Channel", Channel)
    client = SimpleNamespace(get_entity=lambda _: Channel())
    assert channel(client, "museum", "1").id == 1
    with pytest.raises(Unavailable):
        channel(client, "museum", "2")
    Channel.noforwards = True
    with pytest.raises(Unavailable):
        channel(client, "museum", "1")


def test_live_flood_and_delete(pool, monkeypatch):
    from telethon.errors import FloodWaitError

    from wardata import reader

    with pool.connection() as db:
        sid = db.execute("""INSERT INTO sources(origin,external_id,handle,title,permissions,paused)
        VALUES('telegram','25','demo','Test','{read,archive}',false) RETURNING id""").fetchone()[
            "id"
        ]
        launch(db, Import(source_id=sid, mode="latest", version=1), "token")

    def fetch(*args):
        raise FloodWaitError(request=None, capture=10)

    monkeypatch.setattr(reader, "telegram_page", fetch)
    assert read_once(pool, object())
    assert not read_once(pool, object())
    with pool.connection() as db:
        assert db.execute("SELECT until_at FROM throttle").fetchone()["until_at"] > datetime.now(
            UTC
        )
        db.execute("UPDATE throttle SET until_at=now()")
        db.execute("UPDATE imports SET available_at=now()")
    record = next(synthetic())
    monkeypatch.setattr(reader, "telegram_page", lambda *_: ([record], True))
    assert read_once(pool, object())
    assert read_once(pool, object())
    with pool.connection() as db:
        assert db.execute("SELECT high_water FROM sources").fetchone()["high_water"] == 1050
        mark_removed(db, 25, [1050])
        mark_removed(db, 25, [1050])
        assert ingest(db, sid, record)[1] == "stale"
        assert db.execute("SELECT body FROM revisions").fetchone()["body"]
        assert (
            db.execute("SELECT count(*) n FROM deliveries WHERE outcome='removed'").fetchone()["n"]
            == 1
        )
