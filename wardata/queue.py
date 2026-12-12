from psycopg.types.json import Jsonb


def enqueue(db, kind, key, source_id=None, revision=None, payload=None, priority=10):
    return db.execute(
        """INSERT INTO jobs(kind,dedup,source_id,revision,payload,priority)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(dedup) DO NOTHING RETURNING id""",
        (kind, key, source_id, revision, Jsonb(payload or {}), priority),
    ).fetchone()


def claim(db, kinds, seconds=120):
    job = db.execute(
        """WITH candidate AS (
        SELECT id FROM jobs WHERE kind=ANY(%s) AND
        ((status='pending' AND available_at<=now()) OR
         (status='running' AND lease_until<now()))
        ORDER BY priority,available_at,id FOR UPDATE SKIP LOCKED LIMIT 1
        ) UPDATE jobs j SET status='running', fence=fence+1,
        lease_until=now()+make_interval(secs=>%s)
        FROM candidate c WHERE j.id=c.id RETURNING j.*""",
        (list(kinds), seconds),
    ).fetchone()
    if job:
        db.execute(
            """UPDATE attempts SET finished=now(),result='expired'
            WHERE job_id=%s AND finished IS NULL""",
            (job["id"],),
        )
        db.execute("INSERT INTO attempts(job_id,fence) VALUES(%s,%s)", (job["id"], job["fence"]))
    return job


class LeaseLost(Exception):
    pass


def renew(db, job, seconds=120):
    if not db.execute(
        """UPDATE jobs SET lease_until=clock_timestamp()+make_interval(secs=>%s)
        WHERE id=%s AND fence=%s AND status='running' AND lease_until>=clock_timestamp()""",
        (seconds, job["id"], job["fence"]),
    ).rowcount:
        raise LeaseLost


def finish(db, job, status="ready", reason=None, delay=0):
    renew(db, job)
    db.execute(
        """UPDATE jobs SET status=%s,reason=%s,lease_until=NULL,
       available_at=now()+make_interval(secs=>%s),
       finished_at=CASE WHEN %s='pending' THEN NULL ELSE clock_timestamp() END WHERE id=%s""",
        (status, reason, delay, status, job["id"]),
    )
    db.execute(
        """UPDATE attempts SET finished=clock_timestamp(),result=%s
        WHERE job_id=%s AND fence=%s""",
        (reason or status, job["id"], job["fence"]),
    )
