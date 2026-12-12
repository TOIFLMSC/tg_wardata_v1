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
        from .capacity import capacity

        db.execute("DELETE FROM selections WHERE expires_at<=now()")
        usage = capacity(db)
        metrics.update(usage)
        if usage["free"] < 64_000_000:
            return metrics
        metrics.update(
            db.execute("""SELECT pg_database_size(current_database()) AS database,
            (SELECT sum(pg_indexes_size(relid))::bigint FROM pg_stat_user_tables) AS indexes,
            (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()) AS connections,
            (SELECT count(*) FROM pg_locks WHERE NOT granted) AS blocked,
            (SELECT coalesce(sum((counts->>'yes')::int-(SELECT count(acknowledged) FROM received
              WHERE selection=s.id)),0)::bigint FROM selections s WHERE owner_name LIKE 'service:%'
              AND state IN ('ready','partial')) unconfirmed,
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


def series(db, hours=1, stage=None):
    minutes = {1: 1, 24: 60, 168: 360, 720: 1440}[hours]
    now = datetime.now(UTC)
    step = timedelta(minutes=minutes)
    end = datetime.fromtimestamp(int(now.timestamp()) // (minutes * 60) * (minutes * 60), UTC)
    start = end - timedelta(hours=hours) + step
    rows = db.execute(
        """SELECT DISTINCT ON (t) date_bin(%s,bucket,%s) AS t,metrics,count(*) OVER (PARTITION BY date_bin(%s,bucket,%s)) observations FROM monitor.samples
        WHERE bucket>=%s ORDER BY t,bucket DESC""",
        (step, start, step, start, start),
    ).fetchall()
    by_time = {r["t"]: r["metrics"] for r in rows}
    counts = {r["t"]: r["observations"] for r in rows}
    for sql in [
        """SELECT date_bin(%s,at,%s) t, count(*) queries,
        count(*) FILTER(WHERE hits=0) empty_results,
        count(*) FILTER(WHERE status='partial') partial,
        count(*) FILTER(WHERE status='error') search_errors,
        count(*) FILTER(WHERE kind='selection') selections,
        count(*) FILTER(WHERE kind='page') pages,
        percentile_cont(.95) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE kind='page') page_ms,
        percentile_cont(.50) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE kind NOT IN ('selection','page')) search50,
        percentile_cont(.95) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE kind NOT IN ('selection','page')) search95,
        percentile_cont(.99) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE kind NOT IN ('selection','page')) search99
        FROM monitor.queries WHERE at>=%s GROUP BY 1""",
        """SELECT date_bin(%s,finished_at,%s) t,
        percentile_cont(.95) WITHIN GROUP(ORDER BY extract(epoch FROM finished_at-created_at)) index95
        FROM jobs WHERE finished_at>=%s AND kind='index' GROUP BY 1""",
        """SELECT date_bin(%s,observed,%s) t,
        count(*) FILTER(WHERE mode='live' AND outcome='new') arrivals,
        count(*) FILTER(WHERE mode!='live' AND outcome='new') history,
        count(*) FILTER(WHERE outcome='edited') edits,
        count(*) FILTER(WHERE outcome='removed') removals,
        count(*) FILTER(WHERE outcome='duplicate') duplicates,
        count(*) FILTER(WHERE parts>1 AND outcome='new') albums,
        count(*) FILTER(WHERE outcome NOT IN ('new','edited','removed','duplicate')) skipped
        FROM deliveries WHERE observed>=%s GROUP BY 1""",
        """WITH complete AS (SELECT revision,max(finished_at) stamp,
        extract(epoch FROM max(finished_at)-min(created_at))::float8 elapsed FROM jobs
        WHERE revision IS NOT NULL GROUP BY revision HAVING bool_and(finished_at IS NOT NULL))
        SELECT date_bin(%s,stamp,%s) t,count(*) completed,
        percentile_cont(.5) WITHIN GROUP(ORDER BY elapsed) p50,
        percentile_cont(.95) WITHIN GROUP(ORDER BY elapsed) p95 FROM complete WHERE stamp>=%s GROUP BY 1""",
    ]:
        for record in db.execute(sql, (step, start, start)):
            t = record.pop("t")
            by_time.setdefault(t, {}).update(record)
    for event in db.execute(
        """SELECT date_bin(%s,u.started,%s) t,count(*) calls,
        count(*) FILTER(WHERE u.status NOT IN ('ready','sending')) model_errors,
        sum(input_tokens) tokens_in,sum(output_tokens) tokens_out,sum(cached_tokens) cached,
        sum(seconds) seconds,sum(images) images,sum(amount)::float8 usd,
        count(*) FILTER(WHERE amount IS NULL) unpriced,
        percentile_cont(.95) WITHIN GROUP(ORDER BY extract(epoch FROM finished-started)::float8) model_p95
        FROM usage u JOIN model_versions m ON m.id=u.model_version
        WHERE started>=%s AND (%s::text IS NULL OR stage=%s) GROUP BY 1""",
        (step, start, start, stage, stage),
    ):
        t = event.pop("t")
        by_time.setdefault(t, {}).update(event)
    return [
        {
            "at": t,
            "values": by_time.get(t),
            "samples": counts.get(t, 0),
            "expected": min(minutes, 1 + int((now - t).total_seconds() // 60)),
        }
        for i in range(hours * 60 // minutes)
        if (t := start + i * step)
    ]
