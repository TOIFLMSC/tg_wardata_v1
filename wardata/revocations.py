"""Write-ahead revocation journal. Never infer consent from a restored database."""

import hashlib
import json
import os

from fastapi import HTTPException


def digest(line):
    return hashlib.sha256(line.encode("ascii")).hexdigest()


def verify(local, db, replay=False):
    row = db.execute("SELECT epoch,ledger_hash FROM settings").fetchone()
    try:
        log = (local.home / "revocations").read_text("ascii")
        if log and not log.endswith("\n"):
            raise ValueError
        lines = log.splitlines()
        if len(lines) < row["epoch"] or (not replay and len(lines) != row["epoch"]):
            raise ValueError
        prev = ""
        for index, line in enumerate(lines, 1):
            entry = json.loads(line)
            if len(entry) == 4 and index <= row["epoch"]:
                # Pre-checksum events can only be trusted up to a known database digest.
                payload, check = line, digest(line)
            else:
                payload, check = entry
            if digest(payload) != check:
                raise ValueError
            number, origin, external, previous = json.loads(payload)
            if number != index or prev != previous:
                raise ValueError
            prev = digest(line)
            if number == row["epoch"] and prev != row["ledger_hash"]:
                raise ValueError
            if number > row["epoch"]:
                purge(db, origin, external, number, prev)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(503, "Требуется сверка журнала отзывов") from exc


def purge(db, origin, external, number, checksum):
    source = db.execute(
        """UPDATE sources SET revoked=true,paused=true,hidden=true,
        permissions='{}',readers='{}',grant_version=grant_version+1,basis=NULL
        WHERE origin=%s AND external_id=%s RETURNING id""",
        (origin, external),
    ).fetchone()
    if source:
        db.execute(
            "UPDATE blobs SET state='pending_delete' WHERE source_id=%s AND state='present'",
            (source["id"],),
        )
        for table in ["jobs", "imports", "posts", "deliveries", "rule_history"]:
            db.execute(f"DELETE FROM {table} WHERE source_id=%s", (source["id"],))
    db.execute("UPDATE settings SET epoch=%s,ledger_hash=%s", (number, checksum))


def revoke(db, source):
    db.execute("SELECT pg_advisory_xact_lock(81237)")
    row = db.execute("SELECT * FROM settings FOR UPDATE").fetchone()
    verify(db.local, db)
    event = [row["epoch"] + 1, source["origin"], source["external_id"], row["ledger_hash"]]
    payload = json.dumps(event, separators=(",", ":"))
    line = json.dumps([payload, digest(payload)], separators=(",", ":"))
    with (db.local.home / "revocations").open("a", encoding="ascii", newline="\n") as journal:
        journal.write(line + "\n")
        journal.flush()
        os.fsync(journal.fileno())
    purge(db, event[1], event[2], event[0], digest(line))
