import io
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from PIL import Image, ImageDraw
from psycopg.types.json import Jsonb
from pydantic import Field, StrictBool

from . import provider, vision
from .access import allowed, ledger
from .api import DB, Admin
from .archive import Strict
from .pipeline import project, reprocess
from .sources import audit, get_source

router = APIRouter(prefix="/v1")


def sample_image():
    image = Image.new("RGB", (256, 256), "white")
    ImageDraw.Draw(image).ellipse((30, 30, 190, 190), fill="green")
    out = io.BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


@router.get("/models")
def models(user: Admin, db: DB):
    config = db.execute("""SELECT daily_usd,quality_approved,
        (SELECT coalesce(sum(coalesce(amount,estimate)),0) FROM usage
        WHERE started>=date_trunc('day',now(),'Europe/Moscow')) spent FROM settings""").fetchone()
    return config | {
        "models": db.execute("SELECT * FROM model_versions WHERE active ORDER BY stage").fetchall(),
        "providers": provider.CATALOG,
        "prices": provider.PRICES,
        "key": provider.configured(db.local),
        "encoder": (db.local.home / "clip.onnx").is_file(),
    }


class Budget(Strict):
    daily_usd: float = Field(ge=0, le=10000)


@router.put("/models/budget")
def budget(data: Budget, user: Admin, db: DB):
    db.execute("UPDATE settings SET daily_usd=%s", (data.daily_usd,))
    audit(db, user, "budget", 1)
    return data


class Quality(Strict):
    approved: StrictBool


@router.put("/models/quality")
def quality(data: Quality, user: Admin, db: DB):
    db.execute(
        """UPDATE settings SET quality_approved=%s,cleanup=cleanup AND %s,
        policy_version=policy_version+1""",
        (data.approved, data.approved),
    )
    audit(db, user, "approve" if data.approved else "disable_compression", 1)
    return data


def probe(pool, cfg, version):
    with pool.connection() as db:
        local = db.local
        ledger(local, db)
        if cfg.provider == "local":
            if cfg.stage == "image_index":
                vision.encode(local, sample_image())
            return
        if not provider.configured(local):
            raise HTTPException(409, "Нужен локальный ключ OpenAI")
        text = (
            "23 мая 2025 года Анна Орлова открыла выставку."
            if cfg.stage in ["text", "embedding"]
            else ""
        )
        images = [sample_image()] if cfg.stage in ["photo", "video"] else []
        audio = provider.audio_sample() if cfg.stage == "audio" else None
        uid = provider.reserve(db, cfg, version, None, 1, text, images, 1 if audio else 0)
    status = "unknown"
    result = {}
    try:
        result = provider.request(local, cfg, text, images, audio)
        status = "invalid"
        values = provider.parse(cfg, result)
        if cfg.stage == "text":
            from .extraction import Facts

            Facts.model_validate(values)
        status = "ready"
    except HTTPException:
        status = "not_sent"
        raise
    finally:
        with pool.connection() as db:
            provider.usage(db, uid, cfg, result, status)


@router.put("/models")
def configure(cfg: provider.Config, user: Admin, request: Request):
    pool = request.app.state.pool
    with pool.connection() as db:
        ledger(db.local, db)
        version = db.execute(
            """INSERT INTO model_versions(stage,model,provider,config,active)
            VALUES(%s,%s,%s,%s,false) RETURNING id""",
            (
                cfg.stage,
                cfg.model,
                cfg.provider,
                Jsonb(cfg.model_dump(exclude={"stage", "model", "provider"})),
            ),
        ).fetchone()["id"]
    try:
        probe(pool, cfg, version)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, "Проверка модели не прошла. Настройки не изменены") from exc
    with pool.connection() as db:
        ledger(db.local, db)
        db.execute("SELECT id FROM settings FOR UPDATE")
        db.execute("UPDATE model_versions SET active=false WHERE stage=%s", (cfg.stage,))
        db.execute("UPDATE model_versions SET active=true WHERE id=%s", (version,))
        audit(db, user, "model", version)
    return {"version": version}


@router.get("/lexicon")
def lexicon(user: Admin, db: DB):
    return db.execute("SELECT * FROM lexicon ORDER BY id DESC").fetchall()


class Term(Strict):
    kind: Literal["names", "terms", "topics"]
    canonical: str = Field(min_length=1, max_length=255)
    aliases: list[str] = Field(max_length=100)
    previous: int | None = None
    active: bool = True


@router.post("/lexicon")
def edit_term(term: Term, user: Admin, db: DB):
    if (
        term.previous
        and not db.execute(
            "UPDATE lexicon SET active=false WHERE id=%s AND active", (term.previous,)
        ).rowcount
    ):
        raise HTTPException(409, "Словарь изменён")
    row = db.execute(
        """INSERT INTO lexicon(kind,canonical,aliases,previous,active) VALUES(%s,%s,%s,%s,%s)
        RETURNING id""",
        (term.kind, term.canonical, term.aliases, term.previous, term.active),
    ).fetchone()
    audit(db, user, "term", row["id"])
    return row


class Correction(Strict):
    field: Literal["names", "terms", "topics"]
    value: str = Field(max_length=255)
    replacement: str = Field(max_length=255)


def target(db, rid):
    row = db.execute(
        """SELECT p.source_id FROM posts p JOIN revisions r ON r.post_id=p.id
                     WHERE r.id=%s""",
        (rid,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Нет редакции")
    src = get_source(db, row["source_id"])
    if not allowed(src, "read"):
        raise HTTPException(403, "Нет доступа")
    return src


@router.post("/revisions/{rid}/correct")
def correct(rid: int, data: Correction, user: Admin, db: DB):
    target(db, rid)
    db.execute(
        "INSERT INTO corrections(revision,field,value,replacement) VALUES(%s,%s,%s,%s)",
        (rid, data.field, data.value, data.replacement),
    )
    audit(db, user, "correct", rid)
    return {"projection": project(db, rid)}


@router.post("/revisions/{rid}/reprocess")
def rerun(rid: int, user: Admin, db: DB):
    reprocess(db, target(db, rid), rid)
    audit(db, user, "reprocess", rid)
    return {"ok": True}


@router.get("/telemetry/traces/{rid}")
def trace(rid: int, user: Admin, db: DB):
    target(db, rid)
    return db.execute(
        """SELECT j.id,j.kind,j.created_at,j.payload->>'stage' stage,j.status,j.reason,
        j.finished_at,a.fence,a.started,a.finished,a.result FROM jobs j LEFT JOIN attempts a
        ON a.job_id=j.id WHERE revision=%s ORDER BY j.id,a.fence""",
        (rid,),
    ).fetchall()
