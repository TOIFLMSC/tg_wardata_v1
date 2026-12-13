"""Plan immutable jobs and publish versioned projections without overwriting corrections."""

import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from .access import allowed
from .extraction import base
from .queue import enqueue
from .rules import ZONE, Rule, local_settings, stages


def plan(db, source, revision, effective, run="first", *, original=None):
    versions = {v["stage"]: v for v in db.execute("SELECT * FROM model_versions WHERE active")}
    assets = db.execute("SELECT * FROM assets WHERE revision=%s", (revision,)).fetchall()
    tasks = [("text", None), ("embedding", None)]
    external = allowed(source, "openai") and (
        original is None or not local_settings(source) or original.send_openai
    )
    if local_settings(source):
        # The index runs independently. Text classification cannot authorize other stages.
        tasks = [("embedding", None)] if external else []
        if effective["text"] == "pending":
            row = db.execute("SELECT body FROM revisions WHERE id=%s", (revision,)).fetchone()
            if row["body"].strip():
                tasks.append(("text", None))
    for asset in assets:
        for stage in {
            "photo": ["photo", "image_index", "compress"],
            "video": ["preview", "video", "video_audio", "compress"],
            "audio": ["audio"],
        }.get(asset["kind"], []):
            tasks.append((stage, asset["id"]))
    for stage, asset_id in tasks:
        model_stage = {"preview": "video", "video_audio": "audio", "compress": "text"}.get(
            stage, stage
        )
        version = versions[model_stage]
        payload = {
            "stage": stage,
            "asset": asset_id,
            "model": version["id"],
            "grant": source["grant_version"],
            "rule": source["version"],
            "run": run,
        }
        job = enqueue(
            db,
            "enrich",
            f"{run}:{revision}:{stage}:{asset_id}",
            source["id"],
            revision,
            payload,
            30 if stage == "compress" else 15,
        )
        if not job:
            continue
        state = effective.get(stage, "pending")
        if stage in ("compress", "preview"):
            state = "pending" if allowed(source, "media") else "blocked_by_grant"
        elif (
            version["provider"] == "openai"
            and not external
            and not (stage == "text" and allowed(source, "text_openai"))
        ):
            state = "blocked_by_grant"
        if state != "pending":
            db.execute(
                "UPDATE jobs SET status=%s,finished_at=now() WHERE id=%s", (state, job["id"])
            )


def reprocess(db, source, revision):
    from fastapi import HTTPException

    if db.execute(
        """SELECT 1 FROM jobs WHERE revision=%s AND status IN ('reconcile','running')""",
        (revision,),
    ).fetchone():
        raise HTTPException(409, "Сначала дождитесь завершения или сверьте оплату")
    plan(db, source, revision, stages(source, Rule.model_validate(source["rules"])), str(uuid4()))


def project(db, revision):
    row = db.execute(
        """SELECT r.*,p.published_at FROM revisions r JOIN posts p ON p.id=r.post_id
         WHERE r.id=%s FOR UPDATE OF r""",
        (revision,),
    ).fetchone()
    from .capacity import require_space

    require_space(db, 4 * len(row["body"].encode()) + 262144)
    fields = base(row["body"], row["published_at"].astimezone(ZONE).date())
    fields.update(
        {
            "body": row["body"],
            "caption": "\n".join(p["text"] for p in row["parts"] if p["media"]),
            "transcript": [],
            "description": [],
            "ocr": [],
            "layers": [],
        }
    )
    vector = None
    for layer in db.execute(
        """SELECT DISTINCT ON(stage,asset) * FROM layers
            WHERE revision=%s ORDER BY stage,asset,id DESC""",
        (revision,),
    ):
        result = layer["result"]
        fields["layers"].append(
            {
                "stage": layer["stage"],
                "asset": layer["asset"],
                "id": layer["id"],
                "version": layer["version"],
                "state": layer["state"],
            }
        )
        if "semantic" in result:
            vector = json.dumps(result["semantic"])
        for key in [
            "names",
            "terms",
            "events",
            "dates",
            "topics",
            "evidence",
            "warnings",
            "ocr",
            "transcript",
            "description",
        ]:
            for value in result.get(key, []):
                if value not in fields[key]:
                    fields[key].append(value)
    for edit in db.execute("SELECT * FROM corrections WHERE revision=%s ORDER BY id", (revision,)):
        values = fields[edit["field"]]
        values[:] = [v for v in values if v != edit["value"]]
        if edit["replacement"] and edit["replacement"] not in values:
            values.append(edit["replacement"])
        if edit["field"] == "names":
            for event in fields["events"]:
                if edit["value"] in event["names"]:
                    event["names"] = [n for n in event["names"] if n != edit["value"]]
                    if edit["replacement"]:
                        event["names"].append(edit["replacement"])
    projection = db.execute(
        """INSERT INTO projections(revision,fields,semantic)
        VALUES(%s,%s,%s::vector) RETURNING id""",
        (revision, Jsonb(fields), vector),
    ).fetchone()["id"]
    from .retrieval import index

    index(db, projection, fields)
    db.execute("UPDATE revisions SET projection=%s WHERE id=%s", (projection, revision))
    return projection
