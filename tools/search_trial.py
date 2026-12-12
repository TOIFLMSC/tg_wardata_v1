"""Synthetic load only. This command never opens the configured archive."""

import json
import socket
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from time import perf_counter

from wardata.access import Actor
from wardata.archive import Part, Record, ingest, seed
from wardata.local import Local
from wardata.metrics import sample
from wardata.retrieval import Query
from wardata.search import ranked


def fixture(db):
    seed(db)
    sid = db.execute("SELECT id FROM sources").fetchone()["id"]
    db.execute(
        """INSERT INTO posts(source_id,external_key,published_at,source_version)
        SELECT %s,n::text,now()-n*interval '1 minute',now() FROM generate_series(2,100000)n""",
        (sid,),
    )
    db.execute("""INSERT INTO revisions(post_id,body,digest,parts,rule_version,grant_version,mode)
        SELECT id,'example '||md5(id::text),md5(id::text),'[]',1,1,'live' FROM posts WHERE id>1""")
    db.execute("""INSERT INTO projections(revision,fields)
        SELECT id,jsonb_build_object('body',body) FROM revisions WHERE id>1""")
    db.execute(
        """UPDATE revisions r SET projection=x.id FROM projections x WHERE r.id=x.revision"""
    )
    db.execute("""UPDATE posts p SET current_revision=r.id FROM revisions r WHERE p.id=r.post_id""")
    db.execute("""INSERT INTO segments SELECT id,'body',fields->>'body',fields->>'body',
        string_to_array(fields->>'body',' ') FROM projections WHERE id>1""")
    db.commit()
    db.autocommit = True
    try:
        db.execute("VACUUM ANALYZE")
    finally:
        db.autocommit = False
    return sid


def trial(local):
    import hashlib

    local.initialize()
    with local.pool() as pool:
        with pool.connection() as db:
            sid = fixture(db)
            size = db.execute("SELECT pg_database_size(current_database()) n").fetchone()["n"]

        def reader(start):
            times = []
            with pool.connection() as db:
                for i in range(201):
                    target = 2 + ((start * 200 + i) * 787) % 99998
                    value = hashlib.md5(str(target).encode(), usedforsecurity=False).hexdigest()
                    query = Query(
                        match={"text": value, "kind": "exact", "fields": ["body"], "expand": []}
                    )
                    t = perf_counter()
                    hits = ranked(db, Actor("admin", "admin"), query)["hits"]
                    db.commit()
                    if [item["id"] for item in hits] != [target]:
                        raise ValueError("invalid results")
                    if i:
                        times.append((perf_counter() - t) * 1000)
            return times

        def importer(offset, stop):
            i = 0
            while True:
                i += 1
                with pool.connection() as db:
                    ingest(
                        db,
                        sid,
                        Record(
                            key=f"late{offset + i}",
                            parts=[
                                Part(
                                    id=100001 + offset + i,
                                    text="Новая запись",
                                    date=datetime.now(UTC),
                                )
                            ],
                        ),
                    )

                if stop.wait(0.1):
                    return i

        with ThreadPoolExecutor(max_workers=7) as workers:
            for monitor in (False, True):
                stop = Event()
                writer = workers.submit(importer, 100000 if monitor else 0, stop)
                try:
                    readers = [workers.submit(reader, i) for i in range(5)]
                    if monitor:
                        sample(pool)
                    values = sorted(t for reader_task in readers for t in reader_task.result())
                finally:
                    stop.set()
                imported = writer.result()
                print(
                    json.dumps(
                        {
                            "bytes": size,
                            "imported": imported,
                            "queries": len(values),
                            "monitor": monitor,
                            "p50_p95_p99_ms": [round(values[n], 2) for n in (499, 949, 989)],
                        }
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            instance = Local(Path(root) / "trial", sock.getsockname()[1])
        try:
            trial(instance)
        finally:
            if (instance.cluster / "postmaster.pid").exists():
                instance.stop()
