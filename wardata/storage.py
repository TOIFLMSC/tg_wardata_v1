import math
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from psycopg.types.json import Jsonb
from pydantic import Field, StrictBool

from .access import visible
from .api import DB, Admin, User, connection
from .archive import Strict
from .capacity import capacity
from .media import blob_path
from .rules import ZONE

router = APIRouter(prefix="/v1")
StreamDB = Annotated[object, Depends(connection, scope="request")]


def forecast(used, quota, daily, days, backlog=0, pace=0, reserved=0):
    def projected(d):
        return used + reserved + max(0, daily) * d + min(backlog, pace * d)

    def crossing(threshold):
        remaining = threshold - used - reserved
        if remaining <= 0:
            return 0
        flow = max(0, daily)
        if pace > 0 and remaining / (pace + flow) <= backlog / pace:
            return math.ceil(remaining / (pace + flow))
        return math.ceil((remaining - (backlog if pace > 0 else 0)) / flow) if flow else None

    size = projected(days)
    return {
        "days": days,
        "daily": daily,
        "projected": size,
        "deficit": max(size - quota, 0),
        "recommended": math.ceil(size / 0.8),
        "cleanup_days": crossing(0.9 * quota),
        "full_days": crossing(quota),
    }


def candidates(db):
    return db.execute("""SELECT b.id,b.size,max(p.published_at) latest,min(a.id) example
        FROM blobs b JOIN assets a ON b.id IN (a.original,a.active)
        JOIN revisions r ON r.id=a.revision JOIN posts p ON p.id=r.post_id
        WHERE b.state='present' GROUP BY b.id
        HAVING bool_and(NOT a.pinned AND a.compression NOT IN ('pending','running')
          AND greatest(a.received,a.switched,b.received)<now()-interval '7 days'
          AND NOT EXISTS(SELECT 1 FROM jobs j WHERE j.revision=a.revision AND
             j.status IN ('pending','running','blocked')))
        ORDER BY latest,b.id""").fetchall()


def remove_pending(db):
    db.execute("SELECT pg_advisory_xact_lock(81237)")
    for blob in db.execute(
        "SELECT * FROM blobs WHERE state='pending_delete' FOR UPDATE"
    ).fetchall():
        path = blob_path(db.local, blob["source_id"], blob["sha"])
        path.unlink(missing_ok=True)
        db.execute("""UPDATE blobs SET state='removed',removed=now() WHERE id=%s""", (blob["id"],))
        db.execute(
            """UPDATE assets SET state='preview',reason='quota' WHERE active=%s""", (blob["id"],)
        )
        db.execute(
            """INSERT INTO storage_events(mode,delta,reason) VALUES('cleanup',%s,'remove')""",
            (-blob["size"],),
        )


def reconcile(db):
    from datetime import UTC

    cutoff = datetime.now(UTC).timestamp() - 3600
    for row in db.execute("SELECT id FROM reservations WHERE until_at<now() FOR UPDATE").fetchall():
        (db.local.home / "incoming" / str(row["id"])).unlink(missing_ok=True)
        db.execute("DELETE FROM reservations WHERE id=%s", (row["id"],))
    for file in (db.local.home / "objects").glob("*/*/*"):
        if not file.is_file() or file.stat().st_mtime >= cutoff:
            continue
        sid = file.parent.parent.name
        if not sid.isdecimal() or len(file.name) != 64:
            continue
        if not db.execute(
            "SELECT id FROM blobs WHERE source_id=%s AND sha=%s AND state='present'",
            (int(sid), file.name),
        ).fetchone():
            file.unlink(missing_ok=True)


def cleanup(pool):
    with pool.connection() as db:
        remove_pending(db)
        reconcile(db)
        info = capacity(db)
        if (
            info["used"] + info["reserved"] < 0.9 * info["quota"]
            or not db.execute(
                "SELECT (cleanup AND quality_approved) AS cleanup FROM settings"
            ).fetchone()["cleanup"]
        ):
            return 0
    removed = 0
    while True:
        with pool.connection() as db:
            db.execute("SELECT pg_advisory_xact_lock(81237)")
            usage = capacity(db)
            if (
                usage["used"] + usage["reserved"] <= 0.8 * usage["quota"]
                or not db.execute(
                    "SELECT (cleanup AND quality_approved) AS cleanup FROM settings"
                ).fetchone()["cleanup"]
            ):
                break
            eligible = candidates(db)
            if not eligible:
                break
            first = eligible[0]
            db.execute("UPDATE blobs SET state='pending_delete' WHERE id=%s", (first["id"],))
        with pool.connection() as db:
            remove_pending(db)
            removed += first["size"]
            if capacity(db)["used"] >= usage["used"]:
                break
    return removed


class Pin(Strict):
    pinned: StrictBool


@router.put("/assets/{aid}/pin")
def pin(aid: int, data: Pin, user: Admin, db: DB):
    db.execute("SELECT pg_advisory_xact_lock(81237)")
    if not db.execute(
        """UPDATE assets a SET pinned=%s FROM blobs b
       WHERE a.id=%s AND b.id=a.original AND b.state='present'""",
        (data.pinned, aid),
    ).rowcount:
        raise HTTPException(409, "Оригинал уже недоступен")
    return {"pinned": data.pinned}


@router.get("/assets/{aid}")
def asset_file(aid: int, user: User, db: StreamDB, thumbnail: bool = False, original: bool = False):
    db.execute("SELECT pg_advisory_xact_lock_shared(81237)")
    clause, args = visible(user)
    row = db.execute(
        f"""SELECT b.*,a.kind,a.thumb FROM assets a JOIN revisions r ON r.id=a.revision
        JOIN posts p ON p.id=r.post_id JOIN sources s ON s.id=p.source_id
        JOIN blobs b ON b.id=CASE WHEN %s THEN a.original ELSE a.active END
        WHERE a.id=%s AND 'media'=ANY(s.permissions) AND {clause}""",
        (original, aid, *args),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Файл недоступен")
    if thumbnail:
        if not row["thumb"]:
            raise HTTPException(404, "Нет превью")
        return Response(bytes(row["thumb"]), media_type="image/jpeg")
    path = blob_path(db.local, row["source_id"], row["sha"])
    if row["state"] != "present" or not path.is_file():
        raise HTTPException(410, "Полная копия недоступна")
    inline = (
        row["kind"] in {"photo", "video", "audio"} and row["mime"] != "application/octet-stream"
    )
    return FileResponse(
        path,
        media_type=row["mime"] if inline else "application/octet-stream",
        filename=None if inline else f"attachment-{aid}.bin",
    )


@router.get("/storage")
def storage(user: Admin, db: DB, days: int = 30, daily: int | None = None):
    if not 0 <= days <= 3650 or (daily is not None and not 0 <= daily <= 10**12):
        raise HTTPException(422, "Проверьте горизонт и скорость")
    usage = capacity(db)
    info = db.execute("""SELECT cleanup,policy_version,
       pg_database_size(current_database()) AS database,
       (SELECT coalesce(sum(size),0)::bigint FROM blobs WHERE state='present') files,
       (SELECT coalesce(sum(octet_length(thumb)),0)::bigint FROM assets) thumbs,
       (SELECT count(*) FROM assets WHERE pinned) pinned,
       (SELECT coalesce(sum(b.size),0)::bigint FROM assets a JOIN blobs b ON b.id=a.active
           WHERE b.state='present') logical,
       (SELECT coalesce(sum(a.expected),0)::bigint FROM assets a JOIN revisions r ON r.id=a.revision
           JOIN jobs j ON j.kind='download' AND j.payload->>'asset'=a.id::text
           WHERE r.mode IN ('latest','dates') AND a.state='pending' AND j.status='pending') backlog
       FROM settings""").fetchone()
    rates = db.execute("""SELECT (SELECT count(*) FROM (SELECT (bucket AT TIME ZONE 'Europe/Moscow')::date AS d
           FROM monitor.timeline WHERE bucket>=now()-interval '31 days'
             AND bucket<date_trunc('day',now(),'Europe/Moscow') GROUP BY 1 HAVING sum(observations)>=1440) full_days) days,
        (max((metrics->>'used')::bigint) FILTER(WHERE bucket=(SELECT max(bucket) FROM monitor.timeline))
        -(array_agg((metrics->>'used')::bigint ORDER BY bucket))[1])::float8/
        greatest(1,extract(epoch FROM max(bucket)-min(bucket))/86400) trend
        FROM monitor.timeline WHERE bucket>now()-interval '30 days'""").fetchone()
    for window in (7, 30):
        rates[str(window)] = db.execute(
            """SELECT coalesce(sum(delta),0)::bigint total FROM storage_events
           WHERE mode='live' AND at>=now()-make_interval(days=>%s)""",
            (window,),
        ).fetchone()["total"] // min(window, max(1, rates["days"]))
    pace = db.execute("""SELECT coalesce(sum(delta),0)::bigint n FROM storage_events
        WHERE mode IN ('dates','latest') AND at>now()-interval '24 hours'""").fetchone()["n"]
    growth = daily if daily is not None else rates["7"] if rates["days"] >= 3 else None
    prediction = (
        None
        if growth is None
        else forecast(
            usage["used"], usage["quota"], growth, days, info["backlog"], pace, usage["reserved"]
        )
    )
    return (
        usage
        | info
        | {
            "forecast": prediction,
            "rates": rates,
            "pace": pace,
            "as_of": datetime.now(ZONE),
            "dedup": max(0, info["logical"] - info["files"]),
            "warning": usage["used"] + usage["reserved"] >= 0.8 * usage["quota"],
        }
    )


class Policy(Strict):
    cleanup: StrictBool
    quota: int = Field(ge=1_000_000_000, le=20_000_000_000)


@router.post("/maintenance/preview")
def preview(data: Policy, user: Admin, db: DB):
    info = capacity(db)
    if data.quota < info["used"] + info["reserved"]:
        raise HTTPException(409, "Квота ниже текущего использования")
    items = candidates(db)
    row = db.execute(
        """INSERT INTO policies(actor,version,plan) SELECT %s,policy_version,%s
        FROM settings RETURNING id,expires""",
        (user.name, Jsonb(data.model_dump())),
    ).fetchone()
    return row | {
        "plan": data,
        "eligible": len(items),
        "bytes": sum(r["size"] for r in items),
        "oldest": items[0]["latest"] if items else None,
        "latest": items[-1]["latest"] if items else None,
        "examples": items[:5],
        "protected": db.execute("SELECT count(*) n FROM blobs WHERE state='present'").fetchone()[
            "n"
        ]
        - len(items),
    }


class Confirmation(Strict):
    id: UUID


@router.post("/maintenance/confirm")
def confirm(data: Confirmation, user: Admin, db: DB):
    info = capacity(db)
    row = db.execute(
        """DELETE FROM policies WHERE id=%s AND actor=%s AND expires>now()
        AND version=(SELECT policy_version FROM settings) RETURNING plan""",
        (data.id, user.name),
    ).fetchone()
    if (
        row
        and row["plan"]["cleanup"]
        and not db.execute("SELECT quality_approved FROM settings").fetchone()["quality_approved"]
    ):
        raise HTTPException(409, "Нужно утвердить профиль качества в разделе моделей")
    if not row or row["plan"]["quota"] < info["used"] + info["reserved"]:
        raise HTTPException(409, "Повторите расчёт")
    db.execute(
        "UPDATE settings SET cleanup=%s,quota=%s,policy_version=policy_version+1",
        (row["plan"]["cleanup"], row["plan"]["quota"]),
    )
    db.execute("INSERT INTO audit(actor,action,result) VALUES(%s,'storage','ok')", (user.name,))
    return row["plan"]
