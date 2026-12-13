import io
import json
import time

import httpx
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from . import codecs, provider, vision
from .access import allowed, ledger
from .backup import checksum
from .extraction import validate
from .media import blob_path, store, temporary
from .pipeline import project
from .queue import LeaseLost, claim, finish, renew
from .rules import ZONE, Rule, stages


class Blocked(Exception):
    pass


def permission(db, job, config):
    ledger(db.local, db)
    source = db.execute(
        "SELECT * FROM sources WHERE id=%s FOR UPDATE", (job["source_id"],)
    ).fetchone()
    payload = job["payload"]
    stage = payload["stage"]
    if (
        config.provider == "openai"
        and db.execute(
            "SELECT id FROM jobs WHERE id=%s AND reason='policy'", (job["id"],)
        ).fetchone()
    ):
        if db.execute(
            "SELECT id FROM usage WHERE job=%s AND status IN ('sending','unknown')", (job["id"],)
        ).fetchone():
            raise Blocked("reconcile")
        raise Blocked("skipped_by_rule")
    if not source or not allowed(source, "archive") or source["grant_version"] != payload["grant"]:
        raise Blocked("blocked_by_grant")
    status = stages(source, Rule.model_validate(source["rules"])).get(stage, "pending")
    if payload["asset"] and not allowed(source, "media"):
        raise Blocked("blocked_by_grant")
    if (
        stage not in ("compress", "preview")
        and config.provider == "openai"
        and not allowed(source, "openai")
        and not (stage == "text" and allowed(source, "text_openai"))
    ):
        raise Blocked("blocked_by_grant")
    if status != "pending":
        raise Blocked(status)
    renew(db, job, 1800)


def paid(pool, job, cfg, seq, text="", images=(), audio=None, seconds=0):
    with pool.connection() as db:
        permission(db, job, cfg)
        saved = db.execute(
            "SELECT result FROM checkpoints WHERE job=%s AND segment=%s", (job["id"], seq)
        ).fetchone()
        if saved:
            return saved["result"]
        previous = db.execute(
            """SELECT status,attempt FROM usage WHERE job=%s AND segment=%s
            ORDER BY id DESC LIMIT 1""",
            (job["id"], seq),
        ).fetchone()
        if previous and previous["status"] in {"sending", "unknown", "ready"}:
            raise Blocked("reconcile")
        number = db.execute(
            "SELECT coalesce(max(attempt),0)+1 n FROM usage WHERE job=%s", (job["id"],)
        ).fetchone()["n"]
        uid = provider.reserve(
            db, cfg, job["payload"]["model"], job["id"], number, text, images, seconds
        )
        db.execute("UPDATE usage SET segment=%s WHERE id=%s", (seq, uid))
        permission(db, job, cfg)
        local = db.local
    result = {}
    status = "unknown"
    try:
        result = provider.request(local, cfg, text, images, audio)
        status = "invalid"
        parsed = provider.parse(cfg, result)
        if cfg.stage == "text" and (
            not isinstance(parsed, dict)
            or set(parsed) != {"facts"}
            or not isinstance(parsed["facts"], list)
        ):
            raise ValueError("schema")
        status = "ready"
        return parsed
    except HTTPException:
        # The local key could not be loaded before the HTTP request.
        status = "not_sent"
        raise
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code < 500:
            status = "rejected"
        raise
    finally:
        with pool.connection() as db:
            provider.usage(db, uid, cfg, result, status)
        if status == "ready":
            with pool.connection() as db:
                permission(db, job, cfg)
                db.execute(
                    "INSERT INTO checkpoints VALUES(%s,%s,%s)", (job["id"], seq, Jsonb(parsed))
                )


def text_layer(pool, job, cfg, row):
    text = row["body"]
    if not text:
        return {}
    if cfg.stage == "embedding":
        return paid(pool, job, cfg, 0, text=text[: min(cfg.max_chars, 6000)])
    anchor = row["published_at"].astimezone(ZONE).date()
    result = {}
    for i, offset in enumerate(range(0, len(text), cfg.max_chars - 64)):
        chunk = text[offset : offset + cfg.max_chars]
        for attempt in range(2):
            try:
                facts = paid(pool, job, cfg, i * 2 + attempt, text=chunk)
                validated = validate(facts, chunk, anchor, offset)
                break
            except (ValueError, KeyError):
                if attempt:
                    raise
        for key, values in validated.items():
            if isinstance(values, list):
                result.setdefault(key, []).extend(values)
        if offset + len(chunk) >= len(text):
            break
    return result


def transcribe(pool, job, cfg, path):
    seconds = codecs.probe(path)["seconds"]
    transcript = []
    for i, start in enumerate(range(0, int(seconds) + 1, 300)):
        if start >= seconds:
            break
        part = codecs.speech(path, start)
        duration = min(300, seconds - start)
        value = paid(pool, job, cfg, i, audio=part, seconds=duration)
        transcript.append(
            {
                "asset": job["payload"]["asset"],
                "from_ms": start * 1000,
                "to_ms": int(1000 * (start + duration)),
                "text": value["transcript"],
            }
        )
    return {"transcript": transcript}


def frames(pool, job, cfg, local, path, asset):
    from PIL import Image

    from .decode import visual

    info = codecs.probe(path)
    seconds = info["seconds"]
    observations = {"ocr": [], "description": [], "metadata": info}
    saved = []
    for i, second in enumerate(sorted({0, seconds * 0.5, max(0, seconds - 1)})):
        jpeg = codecs.still(path, second)
        if not jpeg:
            continue
        with Image.open(io.BytesIO(jpeg)) as image:
            bits, _ = visual(image.convert("RGB"), False)
        ms = int(second * 1000)
        vec = None
        with pool.connection() as db:
            permission(db, job, cfg)
            source = db.execute("SELECT * FROM sources WHERE id=%s", (job["source_id"],)).fetchone()
        if job["payload"]["stage"] == "video" and allowed(source, "embedding"):
            try:
                vec = vision.encode(local, jpeg)
            except ValueError:
                observations["warnings"] = ["frame_encoder"]
        saved.append((ms, jpeg, bits, vec))
        if job["payload"]["stage"] == "video" and cfg.provider == "openai":
            result = paid(pool, job, cfg, i, images=[jpeg])
            for key in ["ocr", "description"]:
                if result[key]:
                    observations[key].append(
                        {
                            "text": result[key],
                            "asset": asset["id"],
                            "from_ms": ms,
                            "to_ms": min(ms + 1000, round(seconds * 1000)),
                            "bbox": [0, 0, 1, 1],
                        }
                    )
    observations["sampled_ms"] = [s[0] for s in saved]
    return observations, saved


def compress(pool, job, cfg, asset, path):
    info = asset["metadata"]
    kind = asset["kind"]
    if (
        asset["state"] != "original"
        or any(info.get(k) for k in ("alpha", "animated", "profile"))
        or (kind == "photo" and (info.get("format") != "JPEG" or info.get("orientation") != 1))
    ):
        return {"decision": "original"}
    size = path.stat().st_size
    with temporary(pool, size + 1048576) as (_, out):
        report = codecs.compress(path, out, kind, "webp" if kind == "photo" else "hevc", size)
        report["decision"] = "original"
        with pool.connection() as db:
            permission(db, job, cfg)
            approved = db.execute("SELECT quality_approved FROM settings").fetchone()[
                "quality_approved"
            ]
            if report["passed"] and approved:
                active = store(db, out, job["source_id"], "compression", checksum(out))
                db.execute(
                    """UPDATE assets SET active=%s,state='compressed',switched=now()
                   WHERE id=%s""",
                    (active, asset["id"]),
                )
                report["decision"] = "compressed"
        return report


def execute(pool, job):
    revision = job["revision"]
    payload = job["payload"]
    if job["kind"] == "index":
        with pool.connection() as db:
            ledger(db.local, db)
            if not allowed(
                db.execute("SELECT * FROM sources WHERE id=%s", (job["source_id"],)).fetchone(),
                "archive",
            ):
                raise Blocked("blocked_by_grant")
            renew(db, job)
            project(db, revision)
            finish(db, job)
        return
    stage = payload["stage"]
    with pool.connection() as db:
        local = db.local
        version = db.execute(
            "SELECT * FROM model_versions WHERE id=%s", (payload["model"],)
        ).fetchone()
        cfg = provider.Config(
            stage=version["stage"],
            provider=version["provider"],
            model=version["model"],
            **version["config"],
        )
        permission(db, job, cfg)
        row = db.execute(
            """SELECT r.*,p.published_at FROM revisions r JOIN posts p
            ON p.id=r.post_id WHERE r.id=%s""",
            (revision,),
        ).fetchone()
        if payload["asset"]:
            asset = db.execute(
                """SELECT a.*,b.sha FROM assets a LEFT JOIN blobs b ON b.id=a.original
                 WHERE a.id=%s""",
                (payload["asset"],),
            ).fetchone()
            if asset["state"] in {"pending", "blocked"}:
                finish(db, job, "pending", "waiting_file", delay=30)
                return
            if not asset["sha"] or asset["reason"] == "decode_failed":
                raise ValueError("file")
            path = blob_path(local, job["source_id"], asset["sha"])
    result = {}
    saved = []
    state = "ready"
    if stage == "image_index":
        result = {"visual": vision.encode(local, bytes(asset["thumb"]))}
    elif stage == "compress":
        result = compress(pool, job, cfg, asset, path)
    elif stage in {"video", "preview"}:
        result, saved = frames(pool, job, cfg, local, path, asset)
        if cfg.provider == "local":
            state = "basic"
    elif cfg.provider == "local":
        state = "basic"
    elif stage in ("text", "embedding"):
        result = text_layer(pool, job, cfg, row)
    elif stage in ("audio", "video_audio"):
        result = transcribe(pool, job, cfg, path)
    elif stage == "photo":
        values = paid(pool, job, cfg, 0, images=[codecs.still(path)])
        result = {
            k: [{"text": v, "asset": asset["id"], "bbox": [0, 0, 1, 1]}]
            for k, v in values.items()
            if v
        }
    if result.get("warnings"):
        state = "partial"
    with pool.connection() as db:
        permission(db, job, cfg)
        if stage == "image_index":
            db.execute(
                "UPDATE assets SET visual=%s::vector WHERE id=%s",
                (json.dumps(result.pop("visual")), asset["id"]),
            )
        elif stage == "compress":
            db.execute(
                "UPDATE assets SET compression=%s,quality=%s WHERE id=%s",
                (result["decision"], Jsonb(result), asset["id"]),
            )
        elif stage in {"video", "preview"}:
            db.execute(
                "UPDATE assets SET metadata=%s,thumb=%s WHERE id=%s",
                (Jsonb(result["metadata"]), saved[0][1] if saved else None, asset["id"]),
            )
            from .capacity import require_space

            require_space(db, sum(len(frame[1]) for frame in saved) * 3)
            for ms, jpeg, bits, vec in saved:
                db.execute(
                    """INSERT INTO frames(asset,ms,thumb,phash,visual) VALUES(%s,%s,%s,%s::bit(64),%s::vector)
                    ON CONFLICT(asset,ms) DO UPDATE SET thumb=excluded.thumb,phash=excluded.phash,
                    visual=coalesce(excluded.visual,frames.visual)""",
                    (asset["id"], ms, jpeg, bits, json.dumps(vec) if vec else None),
                )
        db.execute(
            """INSERT INTO layers(revision,stage,asset,version,job,result,state)
            VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (revision, stage, payload["asset"], version["id"], job["id"], Jsonb(result), state),
        )
        project(db, revision)
        db.execute("DELETE FROM checkpoints WHERE job=%s", (job["id"],))
        finish(db, job, state)


def step(pool):
    with pool.connection() as db:
        ledger(db.local, db)
        job = claim(db, ["index", "enrich"], 1800)
    if not job:
        return False
    try:
        execute(pool, job)
    except LeaseLost:
        pass
    except Exception as exc:  # noqa: BLE001 - isolate failure of a single untrusted item
        state = "failed"
        reason = type(exc).__name__
        if isinstance(exc, Blocked):
            state = str(exc)
        elif isinstance(exc, HTTPException) and exc.status_code in {402, 507}:
            state = "blocked"
            reason = "budget" if exc.status_code == 402 else "capacity"
        elif isinstance(exc, httpx.TransportError):
            state = "reconcile"
        try:
            with pool.connection() as db:
                finish(db, job, state, reason)
                if job["payload"].get("stage") == "compress":
                    db.execute(
                        "UPDATE assets SET compression='failed' WHERE id=%s",
                        (job["payload"]["asset"],),
                    )
        except LeaseLost:
            pass
    return True


def run(local):
    from .runtime import stopping

    with local.pool() as pool:
        while not stopping(local):
            if not step(pool):
                time.sleep(1)
