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
    io = psutil.disk_io_counters()
    if io:
        metrics.update(read_bytes=io.read_bytes, write_bytes=io.write_bytes)
    with pool.connection() as db:
        from .capacity import capacity
        from .operations import assess, maintain

        maintain(db)
        db.execute("DELETE FROM selections WHERE expires_at<=now()")
        usage = capacity(db)
        metrics.update(usage)
        if usage["free"] < 64_000_000:
            return metrics
        metrics.update(
            db.execute("""SELECT pg_database_size(current_database()) AS database,
            (SELECT count(*) FROM assets WHERE pinned) pinned,
            (SELECT count(*) FROM assets WHERE state='preview') evicted,
            (SELECT coalesce(sum(size),0)::bigint FROM blobs WHERE state='present') files,
            (SELECT count(*) FROM attempts WHERE fence>1 AND started>now()-interval '1 hour') retries,
            (SELECT count(*) FROM jobs WHERE status='failed') failed,
            (SELECT count(*) FROM jobs WHERE status='blocked') blocked_jobs,
            (SELECT count(*) FROM received WHERE acknowledged>now()-interval '1 hour') confirmed,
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
        previous = db.execute(
            "SELECT metrics,extract(epoch FROM now()-measured)::float8 dt FROM monitor.samples ORDER BY bucket DESC LIMIT 1"
        ).fetchone()
        if previous and 1 < previous["dt"] <= 125:
            for field in ("read_bytes", "write_bytes"):
                if field in metrics and field in previous["metrics"]:
                    metrics[field + "_rate"] = (
                        max(0, metrics[field] - previous["metrics"][field]) / previous["dt"]
                    )
        assess(db, metrics)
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
    from .capacity import capacity
    from .operations import report

    return row | report(db) | {"critical_space": capacity(db)["free"] < 64_000_000}


def series(db, hours=1, stage=None, model=None):
    minutes = {1: 1, 24: 60, 168: 360, 720: 1440}[hours]
    now = datetime.now(UTC)
    step = timedelta(minutes=minutes)
    end = datetime.fromtimestamp(int(now.timestamp()) // (minutes * 60) * (minutes * 60), UTC)
    start = end - timedelta(hours=hours) + step
    rows = db.execute(
        """SELECT DISTINCT ON (t) date_bin(%s,bucket,%s) AS t,metrics,sum(observations) OVER (PARTITION BY date_bin(%s,bucket,%s)) observations FROM monitor.timeline
        WHERE bucket>=%s ORDER BY t,bucket DESC""",
        (step, start, step, start, start),
    ).fetchall()
    by_time = {r["t"]: r["metrics"] for r in rows}
    counts = {r["t"]: r["observations"] for r in rows}
    for sql in [
        """SELECT date_bin(%s,at,%s) t, count(*) queries,
        count(*) FILTER(WHERE hits=0 AND status IN ('ok','ready') AND kind!='page') empty_results,
        count(*) FILTER(WHERE status='partial') partial,
        count(*) FILTER(WHERE status='error') search_errors,
        count(*) FILTER(WHERE kind='selection') selections,
        count(*) FILTER(WHERE kind='page') pages,
        percentile_cont(.95) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE kind='page') page_ms,
        percentile_cont(.50) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE status!='error' AND kind NOT IN ('selection','page')) search50,
        percentile_cont(.95) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE status!='error' AND kind NOT IN ('selection','page')) search95,
        percentile_cont(.99) WITHIN GROUP(ORDER BY duration_ms) FILTER(WHERE status!='error' AND kind NOT IN ('selection','page')) search99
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
        """WITH complete AS (SELECT revision,coalesce(payload->>'run','first') batch,max(finished_at) stamp,
        extract(epoch FROM max(finished_at)-min(created_at))::float8 elapsed FROM jobs
        WHERE revision IS NOT NULL GROUP BY revision,batch HAVING bool_and(finished_at IS NOT NULL))
        SELECT date_bin(%s,stamp,%s) t,count(*) FILTER (WHERE batch='first') completed,
        count(*) FILTER (WHERE batch!='first') reprocessed,
        percentile_cont(.5) WITHIN GROUP(ORDER BY elapsed) FILTER (WHERE batch='first') p50,
        percentile_cont(.95) WITHIN GROUP(ORDER BY elapsed) FILTER (WHERE batch='first') p95
        FROM complete WHERE stamp>=%s GROUP BY 1""",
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
        WHERE started>=%s AND (%s::text IS NULL OR stage=%s) AND (%s::text IS NULL OR m.model=%s) GROUP BY 1""",
        (step, start, start, stage, stage, model, model),
    ):
        t = event.pop("t")
        by_time.setdefault(t, {}).update(event)
    for t, count in counts.items():
        if count:
            for metric in (
                "arrivals",
                "history",
                "edits",
                "removals",
                "duplicates",
                "skipped",
                "albums",
                "completed",
                "reprocessed",
                "calls",
                "queries",
                "pages",
                "selections",
                "search_errors",
                "empty_results",
                "partial",
                "model_errors",
            ):
                by_time[t].setdefault(metric, 0)
    return [
        {
            "at": t,
            "values": by_time.get(t),
            "samples": int(counts.get(t, 0)),
            "expected": min(minutes, 1 + int((now - t).total_seconds() // 60)),
        }
        for i in range(hours * 60 // minutes)
        if (t := start + i * step)
    ]
