"""Pipeline health. No content or credentials in resource history."""

from datetime import UTC, datetime

MESSAGES = {
    "budget": "Израсходовано 80% дневного бюджета. Проверьте расходы моделей.",
    "billing": "Есть вызовы с неизвестной стоимостью. Проверьте журнал и очередь.",
    "provider": "За 15 минут несколько вызовов завершились с ошибкой. Проверьте модели.",
    "disk": "Достигнут порог хранилища. Проверьте место и расчёт очистки.",
    "waiting": "Задания ждут больше пяти минут. Проверьте обработчик и очередь.",
    "lease": "Обработчик не продлил аренду. Проверьте процессы.",
    "delivery": "Заря не подтвердила часть выборки за десять минут.",
    "backup": "Нет свежей копии. Создайте её на отдельном диске.",
    "source": "Канал пропустил три проверки. Проверьте расписание и процесс чтения.",
    "search": "За пять минут произошло несколько ошибок поиска.",
}


def maintain(db):
    db.execute("""INSERT INTO monitor.rollups
        SELECT 'hour',date_trunc('hour',bucket,'UTC') h,count(*),
        (array_agg(metrics ORDER BY bucket DESC))[1],
        max((metrics->>'pending')::int),max((metrics->>'used')::bigint)
        FROM monitor.samples WHERE bucket<date_trunc('hour',now(),'UTC')
        AND (bucket>=date_trunc('hour',now(),'UTC')-interval '2 hours' OR NOT EXISTS(
          SELECT 1 FROM monitor.rollups r WHERE r.unit='hour'
          AND r.bucket=date_trunc('hour',monitor.samples.bucket,'UTC')))
        GROUP BY h ON CONFLICT(unit,bucket) DO UPDATE SET metrics=excluded.metrics,
         observations=excluded.observations,peak_pending=excluded.peak_pending,peak_used=excluded.peak_used""")
    db.execute("""INSERT INTO monitor.rollups
        SELECT 'day',date_trunc('day',bucket,'UTC') d,sum(observations),
        (array_agg(metrics ORDER BY bucket DESC))[1],max(peak_pending),max(peak_used)
        FROM monitor.rollups h WHERE unit='hour' AND bucket<date_trunc('day',now(),'UTC')
        AND (bucket>=date_trunc('day',now(),'UTC')-interval '2 days' OR NOT EXISTS(
           SELECT 1 FROM monitor.rollups r WHERE r.unit='day' AND r.bucket=date_trunc('day',h.bucket,'UTC')))
        GROUP BY d ON CONFLICT(unit,bucket) DO UPDATE SET metrics=excluded.metrics,
        observations=excluded.observations,peak_pending=excluded.peak_pending,peak_used=excluded.peak_used""")
    db.execute("""DELETE FROM monitor.samples m WHERE bucket<date_trunc('hour',now()-interval '14 days','UTC')
        AND EXISTS(SELECT 1 FROM monitor.rollups WHERE unit='hour' AND bucket=date_trunc('hour',m.bucket,'UTC'))""")
    db.execute("""DELETE FROM monitor.rollups h WHERE (unit='hour'
        AND bucket<date_trunc('day',now()-interval '90 days','UTC')
        AND EXISTS(SELECT 1 FROM monitor.rollups WHERE unit='day' AND bucket=date_trunc('day',h.bucket,'UTC')))
        OR (unit='day' AND bucket<now()-interval '13 months')""")
    db.execute("DELETE FROM monitor.queries WHERE at<now()-interval '90 days'")
    db.execute("DELETE FROM monitor.alerts WHERE resolved<now()-interval '13 months'")
    db.execute("DELETE FROM policies WHERE expires<now()")
    db.execute("DELETE FROM previews WHERE created<now()-interval '1 day'")


def assess(db, metrics):
    signals = db.execute("""SELECT
        (SELECT daily_usd>0 AND coalesce(sum(coalesce(u.amount,u.estimate)),0)>=0.8*daily_usd
         FROM settings LEFT JOIN usage u ON u.started>=date_trunc('day',now(),'Europe/Moscow')
         GROUP BY daily_usd) budget,
        EXISTS(SELECT 1 FROM usage WHERE status IN ('unknown','sending')
          AND started<now()-interval '10 minutes') billing,
        (SELECT count(*)>=3 FROM usage WHERE started>now()-interval '15 minutes'
         AND status NOT IN ('ready','sending','reviewed')) provider,
        EXISTS(SELECT 1 FROM jobs WHERE status='pending' AND available_at<now()-interval '5 minutes') waiting,
        EXISTS(SELECT 1 FROM jobs WHERE status='running' AND lease_until<now()) lease,
        EXISTS(SELECT 1 FROM selections s WHERE owner_name LIKE 'service:%' AND
         state IN ('ready','partial') AND as_of<now()-interval '10 minutes' AND
         (counts->>'yes')::int>(SELECT count(acknowledged) FROM received WHERE selection=s.id)) delivery,
        NOT EXISTS(SELECT 1 FROM monitor.copies WHERE copied>=now()-interval '1 day') backup,
        EXISTS(SELECT 1 FROM sources s WHERE NOT paused AND NOT revoked
          AND 'archive'=ANY(permissions) AND (valid_until IS NULL OR valid_until>now())
          AND next_check<now()-make_interval(secs=>3*coalesce((rules->>'interval')::int,300))
          AND NOT EXISTS(SELECT 1 FROM imports WHERE source_id=s.id AND mode='live'
             AND status='pending' AND available_at>now())
          AND NOT EXISTS(SELECT 1 FROM throttle WHERE key=s.origin AND until_at>now())) source,
        (SELECT count(*)>=3 FROM monitor.queries WHERE status='error'
          AND at>=now()-interval '5 minutes') search""").fetchone()
    signals["disk"] = (
        metrics["used"] + metrics["reserved"] >= 0.8 * metrics["quota"]
        or metrics["free"] < 512_000_000
    )
    active = [k for k, v in signals.items() if v]
    db.execute(
        "UPDATE monitor.alerts SET resolved=now() WHERE resolved IS NULL AND NOT code=ANY(%s)",
        (active,),
    )
    db.execute(
        """INSERT INTO monitor.alerts(code) SELECT unnest(%s::text[])
        ON CONFLICT(code) WHERE resolved IS NULL DO UPDATE SET seen=now()""",
        (active,),
    )


def report(db):
    alerts = db.execute("""SELECT code,started,resolved FROM monitor.alerts
        WHERE resolved IS NULL OR resolved>=now()-interval '24 hours'
        ORDER BY resolved NULLS FIRST,started DESC LIMIT 25""").fetchall()
    for alert in alerts:
        alert["message"] = MESSAGES.get(alert["code"], alert["code"])
        alert["seconds"] = int(
            ((alert["resolved"] or datetime.now(UTC)) - alert["started"]).total_seconds()
        )
    sources = db.execute("""SELECT s.id,s.checked,s.paused,s.next_check,
        (SELECT count(*) FROM jobs WHERE source_id=s.id AND status='pending') waiting,
        (SELECT count(*) FROM jobs WHERE source_id=s.id AND status IN ('failed','reconcile','blocked')) errors,
        (SELECT max(extract(epoch FROM now()-created_at))::float8 FROM jobs
          WHERE source_id=s.id AND status='pending') age
        FROM sources s WHERE NOT revoked ORDER BY s.id""").fetchall()
    return {
        "alerts": alerts,
        "models": [
            m["model"]
            for m in db.execute("SELECT DISTINCT model FROM model_versions ORDER BY model")
        ],
        "budget": db.execute("""SELECT daily_usd::float8 daily, (SELECT coalesce(sum(coalesce(amount,estimate)),0)::float8 FROM usage
        WHERE started>=date_trunc('day',now(),'Europe/Moscow')) spent FROM settings""").fetchone(),
        "sources": sources,
        "backup": db.execute("SELECT max(copied) last FROM monitor.copies").fetchone()["last"],
    }
