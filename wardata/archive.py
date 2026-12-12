import hashlib
import json
from datetime import UTC, datetime

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .access import allowed, visible
from .queue import enqueue


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Part(Strict):
    id: int = Field(gt=0)
    text: str = Field(default="", max_length=65536)
    date: AwareDatetime
    edited: AwareDatetime | None = None
    media: dict | None = None


class Record(Strict):
    forwarded: bool = False
    language: str | None = None
    key: str = Field(min_length=1, max_length=128)
    parts: list[Part] = Field(min_length=1, max_length=100)


def without_files(parts):
    # Keep only the type so captions remain searchable. Never keep a remote file ID.
    return [
        p | {"media": {"kind": p["media"]["kind"], "omitted": True}} if p["media"] else p
        for p in parts
    ]


def ingest(db, source_id, record, mode="live", snapshot=None):
    source = db.execute("SELECT * FROM sources WHERE id=%s FOR UPDATE", (source_id,)).fetchone()
    if not source or not allowed(source, "archive"):
        raise HTTPException(403, "Сбор запрещён")
    from .capacity import require_space

    require_space(db, 8 * len(record.model_dump_json().encode()))
    from .rules import text_only

    parts = sorted(record.parts, key=lambda x: x.id)
    omit = text_only(source, snapshot)
    data = [p.model_dump(mode="json", exclude={"edited"}) for p in parts]
    if omit:
        data = without_files(data)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    published = min(p.date for p in parts)
    version = max(p.edited or p.date for p in parts)
    post = db.execute(
        """SELECT p.*,r.digest,r.parts FROM posts p JOIN revisions r
       ON r.id=p.current_revision WHERE source_id=%s AND external_key=%s FOR UPDATE OF p""",
        (source_id, record.key),
    ).fetchone()
    if post:
        pid = post["id"]
        if version < post["source_version"] or post["removed_at"]:
            return pid, "stale"
        previous = post["parts"]
        same = digest == post["digest"] or (omit and data == without_files(previous))
        # Only a new explicit import may recover downloads cancelled by policy.
        recover = (
            same
            and not omit
            and mode in {"latest", "dates"}
            and db.execute(
                "SELECT id FROM assets WHERE revision=%s AND state='skipped_by_rule' LIMIT 1",
                (post["current_revision"],),
            ).fetchone()
        )
        if same and not recover:
            db.execute("UPDATE posts SET source_version=%s WHERE id=%s", (version, pid))
            return pid, "duplicate"
        # A deliberate reimport with files may complete an unchanged text-only post.
        if not omit and any((p["media"] or {}).get("omitted") for p in previous):
            stripped = without_files(data)
            extends = all(p in data or p in stripped for p in previous)
            if (
                mode == "live"
                and extends
                and len(data) == len(previous)
                and version == post["source_version"]
            ):
                return pid, "duplicate"
        else:
            extends = len(data) > len(previous) and all(p in data for p in previous)
        if version == post["source_version"] and not extends and not recover:
            return pid, "conflict"
    else:
        pid = db.execute(
            """INSERT INTO posts(source_id,external_key,published_at,source_version)
            VALUES(%s,%s,%s,%s) RETURNING id""",
            (source_id, record.key, published, version),
        ).fetchone()["id"]
    body = "\n".join(p.text for p in parts if p.text)
    revision = db.execute(
        """INSERT INTO revisions(post_id,digest,body,parts,rule_version,grant_version,mode)
        VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            pid,
            digest,
            body,
            Jsonb(data),
            snapshot["source_version"] if snapshot else source["version"],
            source["grant_version"],
            mode,
        ),
    ).fetchone()["id"]
    projection = db.execute(
        """INSERT INTO projections(revision,fields) VALUES(%s,%s) RETURNING id""",
        (revision, Jsonb({"body": body})),
    ).fetchone()["id"]
    from .retrieval import index

    index(db, projection, {"body": body})
    db.execute("UPDATE revisions SET projection=%s WHERE id=%s", (projection, revision))
    db.execute(
        "UPDATE posts SET current_revision=%s,source_version=%s,published_at=%s WHERE id=%s",
        (revision, version, published, pid),
    )
    from .media import register

    if not omit:
        register(db, source, revision, parts, mode)
    from .rules import Rule, stages

    rule = Rule.model_validate(source["rules"])
    initial = Rule.model_validate(snapshot["rules"]) if snapshot else rule
    effective = stages(source, initial)
    for name, value in stages(source, rule).items():
        if value != "pending":
            effective[name] = value
    db.execute(
        "UPDATE posts SET hidden=%s WHERE id=%s",
        (any(x.casefold() in body.casefold() for x in initial.hide), pid),
    )
    enqueue(
        db,
        "index",
        f"index:{revision}",
        source_id,
        revision,
        {"effective": effective, "version": source["version"]},
    )
    from .pipeline import plan

    plan(db, source, revision, effective, original=initial)
    return pid, "edited" if post else "new"


def seed(db):
    sid = db.execute("""INSERT INTO sources(origin,external_id,title,permissions,readers,basis,paused)
        VALUES('synthetic','museum','Городская афиша',
        '{read,archive,media,model,embedding,brief}','{reader}','Учебная запись',false)
        ON CONFLICT(origin,external_id) DO UPDATE SET external_id=excluded.external_id RETURNING id""").fetchone()[
        "id"
    ]
    return ingest(
        db,
        sid,
        Record(
            key="1",
            parts=[
                Part(
                    id=1,
                    date=datetime(2025, 5, 24, 7, tzinfo=UTC),
                    text="23 мая 2025 года Анна Орлова открыла выставку „Север“ в музее.",
                )
            ],
        ),
    )


COLUMNS = """p.id,p.source_id,p.published_at,p.removed_at,p.external_key,s.title,s.handle,s.origin,
       r.id revision,r.projection,r.body,r.created_at,r.parts,x.fields"""
JOIN = """ FROM posts p JOIN sources s ON s.id=p.source_id JOIN revisions r ON r.post_id=p.id
        JOIN projections x ON x.id=r.projection """


def detail(db, user, pid, revision=None, projection=None):
    clause, args = visible(user)
    post = db.execute(
        f"""SELECT {COLUMNS} {JOIN} WHERE {clause} AND p.id=%s
        AND r.id=coalesce(%s,p.current_revision)""",
        (*args, pid, revision),
    ).fetchone()
    if not post:
        raise HTTPException(404, "Публикация недоступна")
    if projection is not None:
        layer = db.execute(
            "SELECT fields FROM projections WHERE id=%s AND revision=%s",
            (projection, post["revision"]),
        ).fetchone()
        if not layer:
            raise HTTPException(404, "Нет версии разметки")
        post.update(projection=projection, fields=layer["fields"])
    post["steps"] = db.execute(
        """SELECT id,kind,payload->>'stage' stage,status,reason,fence FROM jobs WHERE revision=%s ORDER BY id""",
        (post["revision"],),
    ).fetchall()
    post["assets"] = db.execute(
        """SELECT a.id,a.part,a.kind,a.expected,a.state,a.reason,a.pinned,
        a.metadata,a.compression,a.thumb IS NOT NULL has_thumb,b.mime,b.size,b.sha,
        o.sha original_sha,o.state original_state FROM assets a LEFT JOIN blobs b ON b.id=a.active
        LEFT JOIN blobs o ON o.id=a.original WHERE a.revision=%s ORDER BY a.part""",
        (post["revision"],),
    ).fetchall()
    return post


class Query(Strict):
    text: str = Field(default="", max_length=1024)
    limit: int = Field(default=30, ge=1, le=100)


def search(db, user, query):
    clause, args = visible(user)
    hits = db.execute(
        f"""SELECT {COLUMNS} {JOIN} WHERE {clause} AND r.id=p.current_revision
        AND strpos(lower(r.body collate pg_unicode_fast),lower(%s collate pg_unicode_fast))>0
        ORDER BY p.published_at DESC,p.id DESC LIMIT %s""",
        (*args, query.text, query.limit),
    ).fetchall()
    return {"ranked": True, "hits": hits, "degraded": [], "coverage": {"mode": "ranked"}}
