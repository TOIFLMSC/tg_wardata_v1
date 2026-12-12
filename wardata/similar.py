import json
import subprocess
from time import perf_counter

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from . import vision
from .access import ledger, visible
from .api import User
from .backup import checksum
from .media import inspect_photo, temporary
from .search import log_query

router = APIRouter(prefix="/v1")


def similar(pool, user, aid, file, limit):
    start = perf_counter()
    if (aid is None) == (file is None) or not 1 <= limit <= 100:
        raise HTTPException(422, "Укажите один образец")
    if user.role == "service":
        raise HTTPException(403, "Нужна роль читателя")
    scope, args = visible(user)
    with pool.connection() as db:
        ledger(db.local, db)
        if aid is not None:
            row = db.execute(
                f"""SELECT a.phash::text bits,a.visual::text vector,a.descriptor::text basic,
                b.sha,active.sha current_sha FROM assets a JOIN revisions r ON r.id=a.revision
                JOIN posts p ON p.id=r.post_id JOIN sources s ON s.id=p.source_id
                JOIN blobs b ON b.id=a.original JOIN blobs active ON active.id=a.active
                WHERE {scope} AND a.id=%s AND a.kind='photo'""",
                (*args, aid),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Нет образца")
            bits, vector, basic, hashes = (
                row["bits"],
                row["vector"],
                row["basic"],
                [row["sha"], row["current_sha"]],
            )
        else:
            import base64

            with temporary(pool, 12_000_000) as (_, path):
                data = file.read(12_000_001)
                if len(data) > 12_000_000:
                    raise HTTPException(413, "Образец больше 12 МБ")
                path.write_bytes(data)
                try:
                    info = inspect_photo(path)
                except (ValueError, subprocess.SubprocessError) as exc:
                    raise HTTPException(422, "Не удалось декодировать фото") from exc
                bits = info["phash"]
                hashes = [checksum(path)]
                basic = json.dumps(info["descriptor"])
                try:
                    vector = json.dumps(vision.encode(db.local, base64.b64decode(info["thumb"])))
                except ValueError:
                    vector = None
        rows = db.execute(
            f"""WITH accessible AS (
            SELECT a.*,p.id pid,r.id rid,p.published_at,s.id sid,s.title,r.body,s.handle,s.origin,
                b.sha orig,c.sha current_sha FROM assets a JOIN revisions r ON r.id=a.revision
                JOIN posts p ON p.current_revision=r.id JOIN sources s ON s.id=p.source_id
                LEFT JOIN blobs b ON b.id=a.original LEFT JOIN blobs c ON c.id=a.active
                WHERE {scope} AND a.id<>%s)
            SELECT pid id,rid revision,sid source_id,title,body,published_at,origin,
              a.id asset_id,a.state,d.ms,d.identical,
              bit_count(d.phash # %s::bit(64)) distance,1-(d.visual <=> %s::vector) similarity,
              1-(a.descriptor <=> %s::vector) basic FROM accessible a CROSS JOIN LATERAL (
                SELECT NULL::int ms,a.phash,a.visual,a.orig=ANY(%s) OR a.current_sha=ANY(%s) identical
                    WHERE a.kind='photo'
                UNION ALL SELECT f.ms,f.phash,f.visual,false FROM frames f WHERE f.asset=a.id
              ) d""",
            (*args, aid or -1, bits, vector, basic, hashes, hashes),
        ).fetchall()

        def score(item):
            if item["identical"]:
                return 3
            if item["distance"] is not None and item["distance"] <= 10:
                return 2 - item["distance"] / 64
            return item["similarity"] or item["basic"] or 0

        hits = []
        seen = set()
        for row in sorted(rows, key=score, reverse=True):
            if row["id"] in seen or score(row) < 0.5:
                continue
            seen.add(row["id"])
            reason = (
                "sha256"
                if row["identical"]
                else "phash"
                if score(row) > 1
                else ("clip" if row["similarity"] is not None else "color")
            )
            row["matched"] = [{"via": reason, "field": "photo", "value": str(row["asset_id"])}]
            hits.append(row)
            if len(hits) >= limit:
                break
        log_query(db, "similar", start, len(hits), "ok")
        degraded = [] if vector else ["encoder"]
        if vector and any(item["similarity"] is None for item in rows):
            degraded.append("incomplete")
        return {"hits": hits, "degraded": degraded}


@router.post("/similar")
async def lookup(
    user: User,
    request: Request,
    asset_id: int | None = Form(None),
    sample: UploadFile | None = None,
    limit: int = Form(30),
):
    return await run_in_threadpool(
        similar, request.app.state.pool, user, asset_id, sample.file if sample else None, limit
    )
