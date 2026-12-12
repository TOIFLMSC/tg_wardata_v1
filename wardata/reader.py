"""One owner per Telegram session. Fetch outside the database transaction."""

import os
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from psycopg import connect
from psycopg.types.json import Jsonb
from telethon import errors, events, types
from telethon.sync import TelegramClient

from .access import allowed, ledger
from .archive import Part, Record, ingest
from .catalog import Directory, public_handles
from .rules import Import, Rule, text_only
from .sources import launch


class Unavailable(Exception):
    pass


def synthetic():
    for i in range(105, 0, -1):
        instant = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=i * 6)
        parts = [
            Part(id=i * 10 + j, date=instant, text=f"Городская хроника № {i} · часть {j + 1}")
            for j in range(3 if i in (80, 30) else 1)
        ]
        yield Record(key=str(i), parts=parts)


def demo_page(before, records=None, size=25):
    available = [
        r
        for r in (records if records is not None else synthetic())
        if not before or max(p.id for p in r.parts) < before
    ]
    return available[:size], len(available) <= size


def channel(client, handle, external=None):
    if not handle:
        raise Unavailable
    entity = client.get_entity("@" + handle)
    if handle.lower() not in public_handles(entity) or (external and str(entity.id) != external):
        raise Unavailable
    return entity


def telegram_part(msg):
    media = None
    if msg.photo or msg.document:
        kind = (
            "photo"
            if msg.photo
            else "video"
            if msg.video
            else "audio"
            if msg.audio or msg.voice
            else "file"
        )
        media = {
            "kind": kind,
            "size": msg.file.size,
            "mime": msg.file.mime_type,
            "remote": str((msg.photo or msg.document).id),
        }
    return Part(
        id=msg.id, date=msg.date, edited=msg.edit_date, text=msg.raw_text or "", media=media
    )


def telegram_page(client, source, before, size=50):
    entity = channel(client, source["handle"], source["external_id"])
    grouped = {}
    blocked = set()
    # Read past the last part of the boundary album. The lookahead is fetched again.
    for msg in client.iter_messages(entity, offset_id=before, wait_time=1):
        if msg.action:
            continue
        key = f"a{msg.grouped_id}" if msg.grouped_id else f"m{msg.id}"
        if len(grouped) >= size and key not in grouped:
            exhausted = False
            break
        item = grouped.setdefault(key, [])
        if msg.noforwards:
            blocked.add(key)
        item.append(msg)
    else:
        exhausted = True
    if blocked:
        # Never pass protected content to storage, including parts of mixed albums.
        raise Unavailable
    return [
        Record(
            key=k,
            parts=[telegram_part(m) for m in messages],
            forwarded=any(m.fwd_from for m in messages),
        )
        for k, messages in grouped.items()
    ], exhausted


def schedule(db, origins):
    due = db.execute(
        """SELECT * FROM sources s WHERE NOT paused AND NOT revoked
        AND origin=ANY(%s) AND 'archive'=ANY(permissions)
        AND (valid_until IS NULL OR valid_until>now()) AND next_check<=now()
        AND NOT EXISTS (SELECT 1 FROM imports WHERE source_id=s.id AND mode='live'
                        AND status IN ('pending','paused'))
        ORDER BY next_check LIMIT 1 FOR UPDATE SKIP LOCKED""",
        (origins,),
    ).fetchone()
    if due:
        launch(db, Import(source_id=due["id"], version=due["version"], mode="live"), str(uuid4()))


def next_run(db, origins):
    schedule(db, origins)
    run = db.execute(
        """SELECT i.* FROM imports i JOIN sources s ON s.id=i.source_id
        WHERE i.status='pending' AND i.available_at<=now() AND s.origin=ANY(%s)
        AND (mode!='live' OR NOT paused) AND NOT revoked
        AND NOT EXISTS(SELECT 1 FROM throttle WHERE key=s.origin AND until_at>now())
        ORDER BY updated,id LIMIT 1""",
        (origins,),
    ).fetchone()
    if not run:
        return None, None
    source = db.execute("SELECT * FROM sources WHERE id=%s", (run["source_id"],)).fetchone()
    if not allowed(source, "archive") or run["grant_version"] != source["grant_version"]:
        fail(db, run, "permission", True)
        return None, None
    return run, source


def fail(db, run, reason, permanent=False, delay=None):
    status = "failed" if permanent or run["retries"] >= 5 else "pending"
    wait = delay if delay is not None else min(600, 2 ** (run["retries"] + 2))
    db.execute(
        """UPDATE imports SET status=%s,reason=%s,retries=retries+1,
        available_at=now()+make_interval(secs=>%s),updated=now(),version=version+1
        WHERE id=%s AND version=%s AND status='pending'""",
        (status, reason, wait, run["id"], run["version"]),
    )
    if status == "failed" and run["mode"] == "live":
        db.execute("UPDATE sources SET paused=true WHERE id=%s", (run["source_id"],))


def apply_page(db, run, records, exhausted):
    sid = run["source_id"]
    source = db.execute("SELECT * FROM sources WHERE id=%s FOR UPDATE", (sid,)).fetchone()
    current = db.execute("SELECT * FROM imports WHERE id=%s FOR UPDATE", (run["id"],)).fetchone()
    if not current or current["status"] != "pending" or current["version"] != run["version"]:
        return
    if not allowed(source, "archive") or run["grant_version"] != source["grant_version"]:
        fail(db, run, "permission", True)
        return
    spec = Import.model_validate(run["spec"])
    if spec.mode == "live" and source["paused"]:
        return
    rule = Rule.model_validate(run["rules"])
    start, end = spec.window()
    before = run["before_id"]
    upper = run["upper_id"]
    accepted = run["accepted"]
    counts = Counter(run["counts"])
    done = exhausted
    reason = "exhausted" if exhausted else None
    tomorrow = False
    limit = Rule.model_validate(source["rules"]).daily
    today = db.execute(
        """SELECT count(*) n FROM deliveries WHERE source_id=%s AND NOT (mode='live' AND outcome='duplicate') AND observed>=
        date_trunc('day',now(),'Europe/Moscow')""",
        (sid,),
    ).fetchone()["n"]
    for record in records:
        ids = [p.id for p in record.parts]
        if upper is None:
            upper = max(ids)
        if max(ids) > upper:
            continue
        overlap = spec.mode == "live" and source["checked"] and max(ids) <= run["lower_id"]
        if (
            overlap
            and not db.execute(
                "SELECT id FROM posts WHERE source_id=%s AND external_key=%s", (sid, record.key)
            ).fetchone()
        ):
            done = True
            reason = "head"
            break
        if today >= limit and not overlap:
            tomorrow = True
            done = False
            reason = "daily_limit"
            break
        before = min(ids)
        instant = min(p.date for p in record.parts)
        if start and instant < start:
            done = True
            reason = "range"
            break
        if not db.execute(
            """INSERT INTO import_seen VALUES(%s,%s) ON CONFLICT DO NOTHING""",
            (run["id"], record.key),
        ).rowcount:
            continue
        decision = "after" if end and instant >= end else rule.decide(record)
        revision = None
        if (
            decision == "accept"
            and text_only(source, run)
            and not any(p.text.strip() for p in record.parts)
            and not db.execute(
                "SELECT id FROM posts WHERE source_id=%s AND external_key=%s", (sid, record.key)
            ).fetchone()
        ):
            decision = "no_text"
        if decision == "accept":
            pid, decision = ingest(db, sid, record, spec.mode, run)
            revision = db.execute(
                "SELECT current_revision FROM posts WHERE id=%s", (pid,)
            ).fetchone()["current_revision"]
            accepted += 1
        counts[decision] += 1
        today += int(not overlap or decision != "duplicate")
        db.execute(
            "INSERT INTO deliveries(source_id,mode,outcome,parts,revision) VALUES(%s,%s,%s,%s,%s)",
            (sid, spec.mode, decision, len(ids), revision),
        )
        if spec.mode == "latest" and accepted >= spec.count:
            done = True
            reason = "count"
            break
        # Subsequent sweeps reread an overlap for edits.
        if spec.mode == "live" and (source["checked"] is None or overlap):
            counts["overlap"] += 1
            if counts["overlap"] >= (20 if run["lower_id"] else 1):
                done = True
                reason = "head"
                break
    db.execute(
        """UPDATE imports SET before_id=%s, upper_id=%s,accepted=%s,counts=%s,
        updated=now(),version=version+1,status=%s,reason=%s,retries=0,
        available_at=CASE WHEN %s THEN
          ((now() AT TIME ZONE 'Europe/Moscow')::date+1)::timestamp AT TIME ZONE 'Europe/Moscow'
          ELSE now()+make_interval(secs=>%s) END WHERE id=%s""",
        (
            before,
            upper,
            accepted,
            Jsonb(dict(counts)),
            "done" if done else "pending",
            reason,
            tomorrow,
            2 if source["origin"] == "telegram" else 0,
            run["id"],
        ),
    )
    if done and spec.mode == "live":
        db.execute(
            """UPDATE sources SET high_water=greatest(high_water,%s),checked=now(),
            next_check=now()+make_interval(secs=>%s) WHERE id=%s""",
            (upper or 0, rule.interval, sid),
        )


def flood(db, seconds):
    db.execute(
        """INSERT INTO throttle VALUES('telegram',now()+make_interval(secs=>%s))
        ON CONFLICT(key) DO UPDATE SET until_at=greatest(throttle.until_at,excluded.until_at)""",
        (seconds,),
    )


def resolve(pool, client):
    with pool.connection() as db:
        item = db.execute("""SELECT * FROM previews WHERE origin='telegram' AND external_id IS NULL
            AND error IS NULL AND created>now()-interval '10 minutes'
            AND NOT EXISTS(SELECT 1 FROM throttle WHERE key='telegram' AND until_at>now())
            ORDER BY created LIMIT 1""").fetchone()
    if not item:
        return False
    try:
        entity = channel(client, item["handle"])
    except errors.FloodWaitError as exc:
        with pool.connection() as db:
            flood(db, exc.seconds)
    except (ValueError, Unavailable, errors.RPCError, OSError):
        with pool.connection() as db:
            db.execute(
                "UPDATE previews SET error='Канал недоступен или защищён' WHERE id=%s",
                (item["id"],),
            )
    else:
        with pool.connection() as db:
            db.execute(
                "UPDATE previews SET external_id=%s,title=%s WHERE id=%s",
                (str(entity.id), entity.title, item["id"]),
            )
    return True


def read_once(pool, client=None):
    with pool.connection() as db:
        ledger(db.local, db)
    if client and resolve(pool, client):
        return True
    with pool.connection() as db:
        run, source = next_run(db, ["synthetic", "telegram"] if client else ["synthetic"])
    if not run:
        return False
    try:
        if source["origin"] == "telegram":
            records, end = telegram_page(client, source, run["before_id"])
        else:
            records, end = demo_page(run["before_id"])
        with pool.connection() as db:
            ledger(db.local, db)
            apply_page(db, run, records, end)
    except errors.FloodWaitError as exc:
        with pool.connection() as db:
            flood(db, exc.seconds)
            fail(db, run, "flood_wait", delay=exc.seconds)
    except (Unavailable, errors.ChannelPrivateError, ValueError) as exc:
        with pool.connection() as db:
            fail(db, run, type(exc).__name__, True)
            db.execute("UPDATE sources SET paused=true WHERE id=%s", (source["id"],))
    except (OSError, errors.RPCError, HTTPException) as exc:
        with pool.connection() as db:
            fail(db, run, type(exc).__name__)
    return True


def mark_removed(db, external_id, ids):
    source = db.execute(
        """SELECT * FROM sources WHERE origin='telegram'
           AND external_id=%s AND NOT revoked FOR UPDATE""",
        (str(external_id),),
    ).fetchone()
    if not source or not allowed(source, "archive"):
        return
    for row in db.execute(
        """UPDATE posts p SET removed_at=now() FROM revisions r
       WHERE p.source_id=%s AND r.id=p.current_revision AND p.removed_at IS NULL
       AND EXISTS(SELECT 1 FROM jsonb_array_elements(r.parts) x WHERE (x->>'id')::bigint=ANY(%s))
       RETURNING p.current_revision""",
        (source["id"], ids),
    ).fetchall():
        db.execute(
            """INSERT INTO deliveries(source_id,mode,outcome,parts,revision)
            VALUES(%s,'live','removed',0,%s)""",
            (source["id"], row["current_revision"]),
        )


def apply_edit(db, channel_id, msg):
    if msg.noforwards or not msg.edit_date:
        return
    source = db.execute(
        """SELECT * FROM sources WHERE origin='telegram' AND external_id=%s
        AND NOT paused AND NOT revoked FOR UPDATE""",
        (str(channel_id),),
    ).fetchone()
    if not source or not allowed(source, "archive"):
        return
    key = f"a{msg.grouped_id}" if msg.grouped_id else f"m{msg.id}"
    row = db.execute(
        """SELECT r.parts FROM posts p JOIN revisions r ON r.id=p.current_revision
        WHERE p.source_id=%s AND p.external_key=%s""",
        (source["id"], key),
    ).fetchone()
    if row and any(p["id"] == msg.id for p in row["parts"]):
        record = Record(
            key=key,
            parts=[telegram_part(msg) if p["id"] == msg.id else Part(**p) for p in row["parts"]],
            forwarded=bool(msg.fwd_from),
        )
        if Rule.model_validate(source["rules"]).decide(record) == "accept":
            pid, outcome = ingest(db, source["id"], record)
            db.execute(
                """INSERT INTO deliveries(source_id,mode,outcome,parts,revision)
                SELECT source_id,'live',%s,%s,current_revision FROM posts WHERE id=%s""",
                (outcome, len(record.parts), pid),
            )


def register_updates(client, pool):
    @client.on(
        events.Raw(
            types=(
                types.UpdateDeleteChannelMessages,
                types.UpdateNewChannelMessage,
                types.UpdateEditChannelMessage,
            )
        )
    )
    async def on_update(update):
        with pool.connection() as db:
            ledger(db.local, db)
            if isinstance(update, types.UpdateDeleteChannelMessages):
                mark_removed(db, update.channel_id, update.messages)
            else:
                channel_id = getattr(update.message.peer_id, "channel_id", None)
                if channel_id:
                    if isinstance(update, types.UpdateEditChannelMessage):
                        apply_edit(db, channel_id, update.message)
                    db.execute(
                        """UPDATE sources SET next_check=now() WHERE origin='telegram'
                        AND external_id=%s AND NOT paused AND NOT revoked""",
                        (str(channel_id),),
                    )


def run_reader(local, telegram=False):
    with connect(**local.options(), autocommit=True) as lock, local.pool() as pool:
        if not lock.execute("SELECT pg_try_advisory_lock(782509) owned").fetchone()["owned"]:
            raise RuntimeError("Уже запущен процесс чтения")
        from .telegram_link import MANUAL
        from .telegram_reader import LinkedReader

        manual = local.home / MANUAL
        manual.unlink(missing_ok=True)
        last_seen = 0

        directory = Directory(local.home, pool)
        linked = LinkedReader(local.home, pool, register_updates)
        client = None
        if telegram:
            client = TelegramClient(
                str(local.home / "telegram"),
                int(os.environ["TG_API_ID"]),
                os.environ["TG_API_HASH"],
                flood_sleep_threshold=0,
                request_retries=0,
                raise_last_call_error=True,
                receive_updates=True,
            )
            # GetDialogs also returns users outside the public directory.
            client.session.save_entities = False
            register_updates(client, pool)
            client.start()
        try:
            from .runtime import stopping

            while not stopping(local):
                lock.execute("SELECT 1")
                from .media import receive

                if not telegram:
                    client = linked.poll()
                elif client.is_connected() and time.monotonic() - last_seen >= 10:
                    manual.touch()
                    last_seen = time.monotonic()
                directory.tick(client)
                worked = read_once(pool, client)
                if client:
                    receive(pool, client)
                if client:
                    import asyncio

                    client.loop.run_until_complete(asyncio.sleep(2))
                else:
                    time.sleep(0.1 if worked else 1)
        finally:
            directory.tick(None)
            if not telegram:
                linked.close()
            elif client:
                manual.unlink(missing_ok=True)
                client.disconnect()
