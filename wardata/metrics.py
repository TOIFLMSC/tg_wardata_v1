from datetime import UTC, datetime, timedelta

import psutil
from psycopg.types.json import Jsonb


def sample(pool):
    vm = psutil.virtual_memory()
    metrics = {
        "cpu": psutil.cpu_percent(interval=0.1),
        "ram": vm.used,
        "capacity": vm.total,
        "process": psutil.Process().memory_info().rss,
    }
    with pool.connection() as db:
        metrics.update(
            db.execute("""SELECT pg_database_size(current_database()) AS database,
            (SELECT sum(pg_indexes_size(relid))::bigint FROM pg_stat_user_tables) AS indexes,
            (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()) AS connections,
            (SELECT count(*) FROM pg_locks WHERE NOT granted) AS blocked,
            (SELECT count(*) FROM jobs WHERE status='pending') AS pending,
            (SELECT count(*) FROM jobs WHERE status='running') AS running,
            coalesce((SELECT extract(epoch FROM now()-min(created_at))::float8
             FROM jobs WHERE status='pending'),0) AS age""").fetchone()
        )
        db.execute(
            """INSERT INTO monitor.samples(bucket,metrics)
            VALUES(date_trunc('minute',now()),%s) ON CONFLICT(bucket) DO UPDATE
            SET measured=excluded.measured,metrics=excluded.metrics""",
            (Jsonb(metrics),),
        )
    return metrics


def health(db):
    row = db.execute("""SELECT max(measured) measured,coalesce(max(measured)>now()-interval '2 minutes',false)
        fresh FROM monitor.samples""").fetchone()
    return row


def series(db, hours=1):
    minutes = {1: 1, 24: 60, 168: 360, 720: 1440}[hours]
    now = datetime.now(UTC)
    step = timedelta(minutes=minutes)
    end = datetime.fromtimestamp(int(now.timestamp()) // (minutes * 60) * (minutes * 60), UTC)
    start = end - timedelta(hours=hours) + step
    rows = db.execute(
        """SELECT DISTINCT ON (t) date_bin(%s,bucket,%s) AS t,metrics FROM monitor.samples
        WHERE bucket>=%s ORDER BY t,bucket DESC""",
        (step, start, start),
    ).fetchall()
    by_time = {r["t"]: r["metrics"] for r in rows}
    return [
        {"at": t, "values": by_time.get(t)}
        for i in range(hours * 60 // minutes)
        if (t := start + i * step)
    ]
