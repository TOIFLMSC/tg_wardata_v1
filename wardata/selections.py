import hashlib
import hmac
from collections import Counter
from datetime import UTC, datetime
from threading import Lock
from time import perf_counter
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi import Query as Param
from psycopg.types.json import Jsonb

from .access import ledger, visible
from .api import DB, User
from .archive import Strict
from .local import read_key
from .media import temporary
from .retrieval import Query, evaluate, expansions
from .search import candidates, coverage, link, log_query, query_vector, ranked

router = APIRouter(prefix="/v1")


# Serialize a key before billing or materialization in the single API process.
_locks = [Lock() for _ in range(256)]


def owner(user):
    return f"{user.role}:{user.name}:{user.version}"


def cursor(db, run, stream, pos):
    raw = f"{run['id']}:{run['owner_name']}:{run['request_hash']}:{stream}:{pos}"
    return (
        f"{pos}."
        + hmac.digest(read_key(db.local.home / "signing").encode(), raw.encode(), "sha256").hex()
    )


def check(db, user, rid):
    run = db.execute(
        "SELECT * FROM selections WHERE id=%s AND owner_name=%s", (rid, owner(user))
    ).fetchone()
    if not run:
        raise HTTPException(404, "Нет доступа к выборке")
    if run["expires_at"] <= datetime.now(UTC) or run["state"] == "cancelled":
        raise HTTPException(410, "Выборка закрыта")
    epoch = db.execute("SELECT epoch FROM settings").fetchone()["epoch"]
    scope, args = visible(user)
    scope = scope.replace(" AND NOT p.hidden", "")
    current = db.execute(
        f"SELECT count(*) n FROM sources s WHERE s.id=ANY(%s) AND {scope}",
        (run["source_ids"], *args),
    ).fetchone()["n"]
    if epoch != run["epoch"] or current != len(run["source_ids"]):
        raise HTTPException(403, "Допуск изменён")
    if (
        user.role != "admin"
        and db.execute(
            """SELECT 1 FROM selection_items i JOIN posts p ON p.id=i.post_id
         WHERE i.selection=%s AND p.hidden LIMIT 1""",
            (rid,),
        ).fetchone()
    ):
        raise HTTPException(403, "Публикация скрыта")
    if (
        user.role == "service"
        and db.execute(
            """SELECT 1 FROM selection_items i JOIN posts p ON p.id=i.post_id
           WHERE i.selection=%s AND i.decision='yes'
             AND i.removed_at IS DISTINCT FROM p.removed_at LIMIT 1""",
            (rid,),
        ).fetchone()
    ):
        raise HTTPException(410, "Статус оригинала изменился. Обновите выборку")
    return run


def metadata(row):
    return {k: row[k] for k in ("id", "counts", "state", "as_of", "expires_at", "coverage")} | {
        "url": f"/v1/selections/{row['id']}",
        "uncertain_url": f"/v1/selections/{row['id']}/items?stream=uncertain",
    }


@router.get("/catalog")
def catalog(user: User, db: DB):
    scope, args = visible(user)
    scope = scope.replace(" AND NOT p.hidden", "")
    return db.execute(
        f"SELECT s.id,s.title,s.handle FROM sources s WHERE {scope} ORDER BY title,id", args
    ).fetchall()


@router.get("/years")
def years(user: User, db: DB, date_field: Literal["published", "event", "mentioned"] = "published"):
    clause, args = visible(user)
    if date_field != "published":
        path = "$.events[*].dates[*]" if date_field == "event" else "$.dates[*]"
        return [
            r["year"]
            for r in db.execute(
                f"""SELECT DISTINCT y AS year FROM posts p
                JOIN sources s ON p.source_id=s.id
                JOIN revisions r ON r.id=p.current_revision
                JOIN projections x ON x.id=r.projection
                CROSS JOIN LATERAL jsonb_path_query(x.fields,%s::jsonpath) d
                CROSS JOIN LATERAL generate_series(
                  extract(year FROM (d->>'start')::date)::int,
                  extract(year FROM ((d->>'end_exclusive')::date-1))::int) y
                WHERE {clause} ORDER BY year""",
                (path, *args),
            )
        ]
    return [
        r["year"]
        for r in db.execute(
            f"""SELECT DISTINCT extract(year FROM
        p.published_at AT TIME ZONE 'Europe/Moscow')::int AS year FROM posts p
        JOIN sources s ON p.source_id=s.id WHERE {clause} ORDER BY year""",
            args,
        )
    ]


@router.post("/search")
def search(query: Query, user: User, request: Request):
    pool = request.app.state.pool
    vector = query_vector(pool, user, query)
    with pool.connection() as db:
        ledger(db.local, db)
        return ranked(db, user, query, vector)


@router.post("/selections", status_code=202)
def create(
    query: Query,
    user: User,
    request: Request,
    idempotency_key: str = Header(min_length=1, max_length=128),
):
    with _locks[hash((owner(user), idempotency_key)) % len(_locks)]:
        return materialize(request.app.state.pool, user, query, idempotency_key)


def materialize(pool, user, query, idempotency_key):
    start = perf_counter()
    digest = hashlib.sha256(query.model_dump_json().encode()).hexdigest()
    with pool.connection() as db:
        ledger(db.local, db)
        old = db.execute(
            "SELECT * FROM selections WHERE owner_name=%s AND request_key=%s",
            (owner(user), idempotency_key),
        ).fetchone()
        if old:
            if old["request_hash"] != digest:
                raise HTTPException(409, "Этот ключ использован для других условий")
            return metadata(check(db, user, old["id"]))
        size = db.execute("SELECT count(*) n FROM posts").fetchone()["n"]
    vector = query_vector(pool, user, query)
    with temporary(pool, 1_000_000 + size * 2048), pool.connection() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        ledger(db.local, db)
        info, ids = coverage(db, user, query)
        run = db.execute(
            """INSERT INTO selections(owner_name,request_key,request_hash,page_size,epoch,source_ids)
            SELECT %s,%s,%s,%s,epoch,%s FROM settings RETURNING *""",
            (owner(user), idempotency_key, digest, query.page_size, ids),
        ).fetchone()
        expanded = expansions(db, query.match)
        counts = Counter({"scope": 0, "yes": 0, "no": 0, "uncertain": 0, "error": 0, "pending": 0})
        info["mode"] = query.mode
        rows = candidates(db, user, query, expanded, vector, True)
        if query.mode == "ranked":
            result = ranked(db, user, query, vector)
            info.update(result["coverage"])
            rows = result["hits"]
        with db.cursor() as writer:
            for ordinal, row in enumerate(rows, 1):
                try:
                    decision, matched = evaluate(row, query, expanded)
                except (TypeError, KeyError, ValueError):
                    decision, matched = "error", []
                counts["scope"] += 1
                counts[decision] += 1
                writer.execute(
                    """INSERT INTO selection_items VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        run["id"],
                        ordinal,
                        row["id"],
                        row["revision"],
                        row["projection"],
                        decision,
                        Jsonb(matched),
                        row["published_at"],
                        row["removed_at"],
                    ),
                )

        state = (
            "partial"
            if info.get("uncertain_candidates")
            or info["history_gaps"]
            or counts["uncertain"] + counts["error"]
            else "ready"
        )
        run = db.execute(
            """UPDATE selections SET state=%s,counts=%s,coverage=%s WHERE id=%s RETURNING *""",
            (state, Jsonb(dict(counts)), Jsonb(info), run["id"]),
        ).fetchone()
        log_query(db, "selection", start, counts["yes"], state)
        ledger(db.local, db)
        return metadata(check(db, user, run["id"]))


@router.get("/selections/{rid}")
def status(rid: UUID, user: User, db: DB):
    run = check(db, user, rid)
    delivery = db.execute(
        """SELECT count(*) sent,count(acknowledged) acknowledged FROM received
        WHERE selection=%s""",
        (rid,),
    ).fetchone()
    return metadata(run) | delivery


def excerpt(row):
    from .retrieval import norm, strings

    fields = dict(strings(row["fields"]))
    focus = list(dict.fromkeys(match["field"] for match in row["matched"]))
    if not focus:
        focus = ["body"] if row["body"] else ["ocr", "description", "transcript"]
    fragments = []
    for field in focus:
        value = fields.get(field, "")
        if not value:
            continue
        key = next((m["value"] for m in row["matched"] if m["field"] == field), "")
        position = norm(value).find(norm(key))
        start = max(0, position - 80)
        fragments.append(
            ("" if field == "body" else f"[{field}] ") + ("…" if start else "") + value[start:]
        )
    text = "\n".join(fragments) or row["body"]
    return text[:1200], len(text) > 1200 or any("…" in v[:24] for v in fragments)


def items(db, user, run, stream="yes", after=0, ordinal=None):
    clause, args = visible(user)
    rows = db.execute(
        f"""SELECT i.ordinal,i.post_id,i.revision,i.projection projection_version,
        i.published_at,coalesce(i.removed_at,p.removed_at) removed_at,i.matched,i.decision,p.source_id,s.title AS source,s.handle,
        s.origin,r.body,r.parts,x.fields FROM selection_items i JOIN posts p ON p.id=i.post_id
        JOIN sources s ON s.id=p.source_id JOIN revisions r ON r.id=i.revision
        JOIN projections x ON x.id=i.projection
        WHERE {clause} AND i.selection=%s AND i.ordinal>%s
        AND ((%s::int IS NULL AND i.decision=%s) OR i.ordinal=%s)
        ORDER BY i.ordinal LIMIT %s""",
        (*args, run["id"], after, ordinal, stream, ordinal, run["page_size"] + 1),
    ).fetchall()
    for row in rows:
        row["url"] = None if row["removed_at"] else link(row)
        row["source_deleted"] = bool(row["removed_at"])
        row["excerpt"], row["truncated"] = excerpt(row)
        row["processing"] = "enriched" if row["fields"].get("layers") else "basic"
        if ordinal is None:
            for k in ("fields", "parts", "body"):
                del row[k]
    return rows


@router.get("/selections/{rid}/items")
def page(
    rid: UUID,
    user: User,
    db: DB,
    cursor_token: str | None = Param(None, alias="cursor"),
    stream: Literal["yes", "uncertain"] = "yes",
):
    run = check(db, user, rid)
    start = perf_counter()
    after = 0
    if cursor_token:
        try:
            after = int(cursor_token.split(".")[0])
            if not hmac.compare_digest(cursor(db, run, stream, after), cursor_token):
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise HTTPException(409, "Неверное продолжение выборки") from exc
    rows = items(db, user, run, stream, after)
    more = len(rows) > run["page_size"]
    rows = rows[: run["page_size"]]
    if user.role == "service" and stream == "yes":
        for row in rows:
            db.execute(
                "INSERT INTO received(selection,ordinal) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                (rid, row["ordinal"]),
            )
    log_query(db, "page", start, len(rows), "ok")
    return metadata(run) | {
        "items": rows,
        "stream": stream,
        "next_cursor": cursor(db, run, stream, rows[-1]["ordinal"]) if more else None,
    }


@router.get("/selections/{rid}/items/{ordinal}")
def full(rid: UUID, ordinal: int, user: User, db: DB):
    rows = items(db, user, check(db, user, rid), ordinal=ordinal)
    if not rows:
        raise HTTPException(404, "Нет записи")
    return rows[0]


class Receipt(Strict):
    ordinals: list[int]


@router.post("/selections/{rid}/ack")
def receipt(rid: UUID, data: Receipt, user: User, db: DB):
    check(db, user, rid)
    n = db.execute(
        """UPDATE received SET acknowledged=coalesce(acknowledged,now())
        WHERE selection=%s AND ordinal=ANY(%s)""",
        (rid, data.ordinals),
    ).rowcount
    if n != len(set(data.ordinals)):
        raise HTTPException(409, "Есть неполученные записи")
    return {"confirmed": n}


@router.delete("/selections/{rid}")
def cancel(rid: UUID, user: User, db: DB):
    check(db, user, rid)
    db.execute("UPDATE selections SET state='cancelled' WHERE id=%s", (rid,))
    db.execute("DELETE FROM selection_items WHERE selection=%s", (rid,))
    return {"cancelled": True}
