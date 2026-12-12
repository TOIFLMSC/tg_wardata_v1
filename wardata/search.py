import json
from collections import Counter
from datetime import datetime, time
from time import perf_counter
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import provider
from .access import visible
from .archive import COLUMNS, JOIN
from .retrieval import WEIGHTS, Query, evaluate, expansions, latin, stem


def where(user, query):
    scope = query.scope
    access, args = visible(user)
    clauses = [access, "r.id=p.current_revision"]
    if scope.source_ids:
        clauses.append("s.id=ANY(%s)")
        args.append(scope.source_ids)
    periods = []
    if scope.date_field == "published" and scope.dates:
        periods.append(scope.dates)
    if scope.published_window:
        periods.append([scope.published_window])
    tz = ZoneInfo(scope.zone)
    for windows in periods:
        clauses.append(
            "(" + " OR ".join("(p.published_at>=%s AND p.published_at<%s)" for _ in windows) + ")"
        )
        for w in windows:
            args.extend([datetime.combine(d, time.min, tz) for d in (w.start, w.until)])
    if scope.languages:
        clauses.append("x.fields->>'language'=ANY(%s)")
        args.append(scope.languages)
    if scope.media_types:
        clauses.append(
            """EXISTS(SELECT 1 FROM assets a WHERE a.revision=r.id AND a.kind=ANY(%s))"""
        )
        args.append(scope.media_types)
    if scope.processing_state:
        clauses.append("EXISTS(SELECT 1 FROM jobs j WHERE j.revision=r.id AND j.status=ANY(%s))")
        args.append(scope.processing_state)
    for field, items in [("names", scope.entity_ids), ("topics", scope.topic_ids)]:
        if items:
            clauses.append("x.fields->%s ?| %s")
            args.extend([field, items])
    return " AND ".join(clauses), args


def query_vector(pool, user, query):
    if query.match.kind != "contextual":
        return None
    if user.role != "admin" or "body" not in query.match.fields or not query.match.text.strip():
        raise HTTPException(
            422, "Контекстный поиск требует разрешения на передачу запроса и поля текста"
        )
    with pool.connection() as db:
        cfg = db.execute(
            "SELECT * FROM model_versions WHERE stage='embedding' AND active"
        ).fetchone()
        if cfg["provider"] != "openai" or not provider.configured(db.local):
            raise HTTPException(422, "Для поиска по смыслу настройте модель векторов текста")
        model = provider.Config(
            stage="embedding", model=cfg["model"], provider="openai", **cfg["config"]
        )
        uid = provider.reserve(db, model, cfg["id"], None, 1, query.match.text, [], 0)
        local = db.local
    response = {}
    status = "unknown"
    try:
        response = provider.request(local, model, text=query.match.text)
        vector = provider.parse(model, response)["semantic"]
        status = "ready"
        return vector
    except Exception as exc:
        raise HTTPException(503, "Нет вектора запроса") from exc
    finally:
        with pool.connection() as db:
            provider.usage(db, uid, model, response, status)


def candidates(db, user, query, variants, vector=None, full=False):
    clause, args = where(user, query)
    similarity = "NULL::float8"
    if vector:
        similarity = "1-(x.semantic <=> %s::vector)"
        args.insert(0, json.dumps(vector))
    match = query.match
    if not full and variants and match.kind in {"lexical", "exact"}:
        words = sorted(set.union(*variants))
        patterns = ["%" + latin(w).replace("_", r"\_") + "%" for w in words]
        filters = ["stems && %s::text[]", "translit LIKE ANY(%s)"]
        other = [list({stem(w) for w in words}), patterns]
        if "typos" in match.expand:
            for word in words:
                if len(word) >= 4:
                    filters.append("translit %%> %s")
                    other.append(latin(word))
            db.execute("SET LOCAL pg_trgm.word_similarity_threshold = 0.25")
        clause += (
            " AND x.id IN (SELECT projection FROM segments WHERE field=ANY(%s) AND ("
            + " OR ".join(filters)
            + "))"
        )
        args.extend([match.fields, *other])
    order = "ASC" if query.sort == "published_asc" else "DESC"
    sql = f"""SELECT {COLUMNS}, {similarity} similarity {JOIN} WHERE {clause}
        ORDER BY p.published_at {order},p.id {order}"""
    if (
        not full
        and match.kind != "contextual"
        and not variants
        and not match.exclude
        and not match.modality
        and query.scope.date_field == "published"
    ):
        sql += " LIMIT %s"
        args.append(query.limit)
    with db.cursor(name="documents") as cur:
        cur.execute(sql, args)
        yield from cur


def coverage(db, user, query):
    clause, args = visible(user)
    clause = clause.replace(" AND NOT p.hidden", "")
    requested = query.scope.source_ids
    if requested:
        clause += " AND s.id=ANY(%s)"
        args.append(requested)
    rows = db.execute(
        f"""SELECT s.id,s.origin,s.checked,s.high_water,
        ARRAY(SELECT daterange((spec->>'start')::date,(spec->>'end')::date,'[]') FROM imports
        WHERE source_id=s.id AND status='done' AND mode='dates') AS windows
        FROM sources s WHERE {clause} ORDER BY id""",
        args,
    ).fetchall()
    ids = [r["id"] for r in rows]
    windows = query.scope.dates if query.scope.date_field == "published" else []
    gaps = [
        r["id"]
        for r in rows
        if r["origin"] == "telegram"
        and (
            query.scope.zone != "Europe/Moscow"
            or not windows
            or any(
                not any(
                    interval.lower <= w.start and interval.upper >= w.until
                    for interval in r["windows"]
                )
                for w in windows
            )
        )
    ]
    if requested and set(requested) != set(ids):
        gaps.append("unavailable")
    return {
        "sources_checked": len(ids),
        "sources_requested": len(requested) or len(ids),
        "history_gaps": gaps,
        "known_archive_only": True,
    }, ids


def link(row):
    if row["origin"] == "telegram" and row.get("handle") and row["parts"]:
        return "https://t.me/" + row["handle"] + "/" + str(row["parts"][0]["id"])
    return None


def rank(items):
    scores = Counter()
    for branch in WEIGHTS:
        members = [item for item in items if any(x["via"] == branch for x in item["matched"])]
        members.sort(
            key=lambda i: max(
                (m.get("score", 0) for m in i["matched"] if m["via"] == branch), default=0
            ),
            reverse=True,
        )
        for pos, item in enumerate(members, 1):
            scores[item["id"]] += WEIGHTS[branch] / (60 + pos)
    items.sort(key=lambda h: scores[h["id"]], reverse=True)


def ranked(db, user, query: Query, vector=None):
    start = perf_counter()
    expanded = expansions(db, query.match)
    info, _ = coverage(db, user, query)
    hits = []
    uncertain = 0
    for row in candidates(db, user, query, expanded, vector):
        outcome, reasons = evaluate(row, query, expanded)
        if outcome == "yes":
            hits.append(row | {"matched": reasons, "url": link(row)})
        elif outcome == "uncertain":
            uncertain += 1
    if query.sort == "relevance":
        rank(hits)
    info["uncertain_candidates"] = uncertain
    log_query(
        db,
        query.match.kind,
        start,
        len(hits),
        "partial" if info["history_gaps"] or uncertain else "ok",
    )
    return {
        "ranked": True,
        "hits": hits[: query.limit],
        "coverage": info,
        "degraded": ["incomplete"] if uncertain or info["history_gaps"] else [],
    }


def log_query(db, kind, start, count, status):
    try:
        with db.transaction():
            db.execute(
                "INSERT INTO monitor.queries(kind,duration_ms,hits,status) VALUES(%s,%s,%s,%s)",
                (kind, (perf_counter() - start) * 1000, count, status),
            )
    except Exception:  # noqa: BLE001 - monitoring cannot block retrieval
        return
