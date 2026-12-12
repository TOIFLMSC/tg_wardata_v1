import base64
import hashlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from .access import allowed, ledger
from .backup import checksum
from .capacity import require_space
from .local import ROOT
from .queue import LeaseLost, claim, enqueue, finish, renew


def blob_path(local, sid, sha):
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError("Invalid object ID")
    return local.home / "objects" / str(int(sid)) / sha[:2] / sha


def register(db, source, revision, parts, mode):
    for part in parts:
        if not part.media or part.media.get("omitted"):
            continue
        granted = allowed(source, "media")
        media = part.media
        asset = db.execute(
            """INSERT INTO assets(revision,part,kind,expected,state)
            VALUES(%s,%s,%s,%s,%s) RETURNING id""",
            (
                revision,
                part.id,
                media["kind"],
                media.get("size"),
                "pending" if granted else "blocked_by_grant",
            ),
        ).fetchone()["id"]
        if granted:
            enqueue(
                db,
                "download",
                f"download:{asset}",
                source["id"],
                revision,
                {
                    "asset": asset,
                    "part": part.id,
                    "remote": media.get("remote"),
                    "version": source["grant_version"],
                    "mode": mode,
                },
                1 if mode == "live" else 8,
            )


def inspect_photo(path, embedding=True):
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ValueError("image_size")
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    with path.open("rb") as stream:
        return json.loads(
            subprocess.run(
                [sys.executable, "-I", ROOT / "wardata/decode.py", str(int(embedding))],
                stdin=stream,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=30,
                env=env,
                check=True,
            ).stdout
        )


def sniff(head):
    for prefix, mime in [
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"GIF8", "image/gif"),
        (b"OggS", "audio/ogg"),
        (b"ID3", "audio/mpeg"),
        (b"\x1aE\xdf\xa3", "video/webm"),
    ]:
        if head.startswith(prefix):
            return mime
    if head[4:8] == b"ftyp":
        if head[8:12] == b"avif":
            return "image/avif"
        return "video/mp4"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


@contextmanager
def temporary(pool, size):
    token = uuid4()
    with pool.connection() as db:
        require_space(db, size)
        db.execute(
            """INSERT INTO reservations VALUES(%s,%s,now()+interval '30 minutes')""", (token, size)
        )
        path = db.local.home / "incoming" / str(token)
    try:
        path.parent.mkdir(exist_ok=True)
        yield token, path
    finally:
        path.unlink(missing_ok=True)
        with pool.connection() as db:
            db.execute("DELETE FROM reservations WHERE id=%s", (token,))


def write_stream(pool, token, path, chunks, expected, job):
    hasher = hashlib.sha256()
    size = 0
    reserved = expected or 0
    with path.open("xb") as f:
        for chunk in chunks:
            if not chunk:
                continue
            if expected and size + len(chunk) > expected:
                raise ValueError("length")
            with pool.connection() as db:
                ledger(db.local, db)
                check_job(db, job)
                if size + len(chunk) > reserved:
                    extra = max(1_048_576, len(chunk))
                    require_space(db, extra)
                    reserved += extra
                db.execute("SELECT id FROM settings FOR UPDATE")
                f.write(chunk)
                f.flush()
                hasher.update(chunk)
                size += len(chunk)
                db.execute(
                    """UPDATE reservations SET size=%s,until_at=now()+interval '30 minutes'
                    WHERE id=%s""",
                    (reserved - size, token),
                )
        f.flush()
        os.fsync(f.fileno())
    if not size or (expected and size != expected):
        raise ValueError("length")
    return hasher.hexdigest()


def store(db, path, sid, mode, sha):
    db.execute("SELECT pg_advisory_xact_lock_shared(81237)")
    db.execute("SELECT pg_advisory_xact_lock(%s)", (sid + 10000000,))
    target = blob_path(db.local, sid, sha)
    size = path.stat().st_size
    with path.open("rb") as stream:
        mime = sniff(stream.read(32))
    if checksum(path) != sha:
        raise ValueError("checksum")
    row = db.execute(
        """SELECT * FROM blobs WHERE source_id=%s AND sha=%s FOR UPDATE""", (sid, sha)
    ).fetchone()
    if row and row["state"] == "present" and target.is_file() and checksum(target) == sha:
        return row["id"]
    target.parent.mkdir(parents=True, exist_ok=True)
    db.execute("SELECT id FROM settings FOR UPDATE")
    os.replace(path, target)
    db.execute("INSERT INTO storage_events(mode,delta,reason) VALUES(%s,%s,'write')", (mode, size))
    return db.execute(
        """INSERT INTO blobs(source_id,sha,size,mime) VALUES(%s,%s,%s,%s)
        ON CONFLICT(source_id,sha) DO UPDATE SET state='present',removed=NULL,received=now()
        RETURNING id""",
        (sid, sha, size, mime),
    ).fetchone()["id"]


def check_job(db, job):
    ledger(db.local, db)
    source = db.execute(
        "SELECT * FROM sources WHERE id=%s FOR UPDATE", (job["source_id"],)
    ).fetchone()
    if (
        not source
        or not allowed(source, "media")
        or source["grant_version"] != job["payload"]["version"]
    ):
        raise HTTPException(403, "Нет допуска")
    renew(db, job, 600)
    asset = db.execute(
        "SELECT * FROM assets WHERE id=%s FOR UPDATE", (job["payload"]["asset"],)
    ).fetchone()
    return source, asset


def download(pool, job, chunks):
    with pool.connection() as db:
        source, asset = check_job(db, job)
    with temporary(pool, asset["expected"] or 0) as (token, path):
        sha = write_stream(pool, token, path, chunks, asset["expected"], job)
        info = {}
        reason = None
        if asset["kind"] == "photo":
            try:
                info = inspect_photo(path, allowed(source, "embedding"))
            except (subprocess.SubprocessError, ValueError, OSError):
                reason = "decode_failed"
        with pool.connection() as db:
            source, asset = check_job(db, job)
            blob = store(db, path, source["id"], job["payload"]["mode"], sha)
            db.execute(
                """UPDATE assets SET state='original',original=%s,active=%s,received=now(),
                reason=%s,thumb=%s,phash=%s::bit(64),descriptor=%s::vector,metadata=%s,
                compression=%s WHERE id=%s""",
                (
                    blob,
                    blob,
                    reason,
                    base64.b64decode(info["thumb"]) if info else None,
                    info.get("phash"),
                    json.dumps(info["descriptor"])
                    if info.get("descriptor") and allowed(source, "embedding")
                    else None,
                    Jsonb(info.get("metadata", {})),
                    "pending"
                    if asset["kind"] in {"photo", "video"} and not reason
                    else "unsupported",
                    asset["id"],
                ),
            )
            finish(db, job)


def telegram_chunks(client, source, payload):
    from .reader import channel

    entity = channel(client, source["handle"], source["external_id"])
    msg = client.get_messages(entity, ids=payload["part"])
    if (
        not msg
        or msg.noforwards
        or str(getattr(msg.photo or msg.document, "id", None)) != payload["remote"]
    ):
        raise ValueError("unavailable")
    yield from client.iter_download(msg.photo or msg.document)


def receive(pool, client=None, fixture=None):
    from telethon import errors

    from .reader import Unavailable, flood

    with pool.connection() as db:
        if not fixture and (
            not client
            or db.execute("""SELECT 1 FROM throttle
            WHERE key='telegram' AND until_at>now()""").fetchone()
        ):
            return False
        job = claim(db, ["download"], 600)
        if not job:
            return False
        source = db.execute("SELECT * FROM sources WHERE id=%s", (job["source_id"],)).fetchone()
    try:
        chunks = fixture(job) if fixture else telegram_chunks(client, source, job["payload"])
        download(pool, job, chunks)
    except LeaseLost:
        pass
    except (Unavailable, errors.RPCError, ValueError, TypeError, OSError, HTTPException) as exc:
        with pool.connection() as db:
            state = "failed"
            delay = 0
            reason = type(exc).__name__
            if isinstance(exc, errors.FloodWaitError):
                state = "pending"
                delay = exc.seconds
                flood(db, delay)
            elif isinstance(exc, HTTPException):
                state = "blocked_by_grant" if exc.status_code == 403 else "blocked"
            elif isinstance(exc, (OSError, errors.RPCError)) and job["fence"] < 4:
                state = "pending"
                delay = 2 ** job["fence"]
            try:
                finish(db, job, state, reason, delay)
            except LeaseLost:
                return True
            db.execute(
                "UPDATE assets SET state=%s,reason=%s WHERE id=%s",
                (state, reason, job["payload"]["asset"]),
            )
    return True
