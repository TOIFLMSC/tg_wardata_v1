import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, Field, StrictBool

from .access import allowed
from .api import DB, Admin
from .archive import Record, Strict
from .revocations import revoke
from .rules import Analysis, Import, Rule, local_settings, permissions, stages, update_rules

router = APIRouter(prefix="/v1")


def get_source(db, sid):
    source = db.execute(
        "SELECT * FROM sources WHERE id=%s AND NOT revoked FOR UPDATE", (sid,)
    ).fetchone()
    if not source:
        raise HTTPException(404, "Источник недоступен")
    return source


def present(source):
    rule = Rule.model_validate(source["rules"])
    return source | {
        "rules": rule,
        "local_settings": local_settings(source),
        "media_analysis": rule.media_analysis,
        "effective": stages(source, rule),
    }


def audit(db, user, action, sid):
    db.execute(
        "INSERT INTO audit(actor,action,object_id,result) VALUES(%s,%s,%s,'ok')",
        (user.name, action, sid),
    )


class Preview(Strict):
    origin: Literal["telegram", "synthetic"]
    handle: str
    title: str = Field(default="", max_length=160)


@router.post("/sources/preview")
def preview(data: Preview, user: Admin, db: DB):
    match = re.fullmatch(
        r"(?:https://t\.me/|@)?([a-zA-Z][a-zA-Z0-9_]{3,31})/?", data.handle.strip()
    )
    if not match:
        raise HTTPException(422, "Укажите публичное имя канала или ссылку t.me")
    handle = match[1].lower()
    demo = data.origin == "synthetic"
    return db.execute(
        """INSERT INTO previews(handle,origin,external_id,title)
        VALUES(%s,%s,%s,%s) RETURNING *""",
        (
            handle,
            data.origin,
            handle if demo else None,
            (data.title.strip() or handle) if demo else None,
        ),
    ).fetchone()


@router.get("/sources/preview/{token}")
def resolved(token: UUID, user: Admin, db: DB):
    row = db.execute(
        "SELECT * FROM previews WHERE id=%s AND created>now()-interval '10 minutes'", (token,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Повторите проверку канала")
    return row


class Create(Strict):
    text_analysis: StrictBool | None = None
    start: StrictBool = False
    save_media: StrictBool = False
    preview_id: UUID
    media_analysis: Analysis = Rule().media_analysis


@router.post("/sources")
def create(data: Create, user: Admin, db: DB):
    row = resolved(data.preview_id, user, db)
    if not row["external_id"] or row["error"]:
        raise HTTPException(409, "Нужна проверка публичного канала")
    return register(
        db,
        user,
        row,
        data.media_analysis,
        start=data.start,
        save_media=data.save_media,
        text_analysis=data.text_analysis,
    )


def register(
    db,
    user,
    row,
    analysis,
    *,
    skip_existing=False,
    start=False,
    save_media=False,
    text_analysis=None,
):
    demo = row["origin"] == "synthetic"
    settings = Rule(
        media_analysis=analysis,
        save_media=demo or save_media,
        text_analysis=None if demo else text_analysis,
    )
    rule = Jsonb(settings.model_dump(mode="json"))
    active = start and not demo
    flags = (
        ["archive", "read", "media", "model", "embedding", "brief"]
        if demo
        else permissions(settings)
        if active
        else []
    )
    source = db.execute(
        """INSERT INTO sources(origin,external_id,handle,title,rules,permissions,basis,readers,paused,managed_collection)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (
            row["origin"],
            row["external_id"],
            row["handle"],
            row["title"],
            rule,
            flags,
            "Учебный канал" if demo else None,
            ["reader"] if demo else [],
            not active,
            active,
        ),
    ).fetchone()
    if not source:
        if skip_existing:
            return None
        renamed = db.execute(
            """UPDATE sources SET handle=%s,title=%s,version=version+1
            WHERE external_id=%s AND origin='telegram' AND NOT revoked AND handle<>%s
            AND %s='telegram' RETURNING *""",
            (row["handle"], row["title"], row["external_id"], row["handle"], row["origin"]),
        ).fetchone()
        if renamed:
            audit(db, user, "rename", renamed["id"])
            return present(renamed)
        raise HTTPException(409, "Такой ID уже зарегистрирован")
    db.execute(
        "INSERT INTO rule_history(source_id,version,rules) VALUES(%s,1,%s)", (source["id"], rule)
    )
    audit(db, user, "create", source["id"])
    if active:
        audit(db, user, "activate", source["id"])
    return present(source)


@router.get("/sources")
def sources(user: Admin, db: DB):
    return [
        present(s)
        for s in db.execute("""SELECT s.*,(SELECT count(*) FROM posts
        WHERE source_id=s.id) total FROM sources s WHERE NOT revoked ORDER BY title,id""")
    ]


@router.get("/sources/{sid}/rules")
def rules(sid: int, response: Response, user: Admin, db: DB):
    source = get_source(db, sid)
    response.headers["ETag"] = f'"{source["version"]}"'
    return present(source)


@router.put("/sources/{sid}/rules")
def save_rules(sid: int, data: Rule, user: Admin, db: DB, if_match: str = Header()):
    source = get_source(db, sid)
    if if_match != f'"{source["version"]}"':
        raise HTTPException(409, "Версия изменилась. Сверьте настройки заново")
    update_rules(db, source, data)
    audit(db, user, "rules", sid)
    return present(get_source(db, sid))


class Example(Strict):
    rule: Rule
    record: Record


@router.post("/rules/test")
def example(data: Example, user: Admin):
    return {"decision": data.rule.decide(data.record)}


class Grant(Strict):
    basis: str = Field(min_length=8, max_length=1024)
    withdrawal: str = Field(min_length=3, max_length=255)
    valid_until: AwareDatetime
    permissions: list[Literal["archive", "media", "read", "model", "embedding", "brief", "openai"]]
    readers: list[Literal["reader"]] = Field(default_factory=list)


@router.post("/sources/{sid}/grant")
def grant(sid: int, data: Grant, user: Admin, db: DB):
    source = get_source(db, sid)
    if (
        source["basis"]
        or source["permissions"]
        or len(data.basis.strip()) < 8
        or len(data.withdrawal.strip()) < 3
        or data.valid_until <= datetime.now(UTC)
        or "archive" not in data.permissions
    ):
        raise HTTPException(409, "Требуется действующий первичный допуск")
    db.execute(
        """UPDATE sources SET permissions=%s,basis=%s,valid_until=%s,readers=%s,
        grant_version=grant_version+1,version=version+1 WHERE id=%s""",
        (
            data.permissions,
            data.basis.strip() + " · " + data.withdrawal,
            data.valid_until,
            data.readers,
            sid,
        ),
    )
    audit(db, user, "grant", sid)
    return present(get_source(db, sid))


class Control(Strict):
    action: Literal["pause", "resume", "hide", "show", "revoke", "activate"]
    version: int | None = None
    rules: Rule | None = None
    confirm: str | None = None


@router.post("/sources/{sid}/actions")
def control(sid: int, data: Control, user: Admin, db: DB):
    source = get_source(db, sid)
    if data.action == "activate":
        if not local_settings(source) or source["permissions"] or source["version"] != data.version:
            raise HTTPException(409, "Настройки изменились. Перечитайте канал.")
        rule = update_rules(db, source, data.rules or Rule())
        db.execute(
            """UPDATE sources SET permissions=%s,readers=%s,paused=false,managed_collection=true,next_check=now()
                      WHERE id=%s""",
            (permissions(rule), ["reader"] if rule.share_reader else [], sid),
        )
    elif data.action == "revoke":
        total = db.execute("SELECT count(*) n FROM posts WHERE source_id=%s", (sid,)).fetchone()[
            "n"
        ]
        if data.confirm != f"{sid}/{total}":
            raise HTTPException(409, "Подтвердите ID и текущее число публикаций")
        revoke(db, source)
    elif data.action in {"pause", "resume"}:
        if data.action == "resume" and not allowed(source, "archive"):
            raise HTTPException(403, "Сбор недоступен для этого канала")
        db.execute(
            "UPDATE sources SET paused=%s,next_check=now() WHERE id=%s",
            (data.action == "pause", sid),
        )
    else:
        db.execute("UPDATE sources SET hidden=%s WHERE id=%s", (data.action == "hide", sid))
    audit(db, user, data.action, sid)
    return {"ok": True}


def launch(db, data, key):
    source = get_source(db, data.source_id)
    if not allowed(source, "archive"):
        raise HTTPException(403, "Архивирование для этого канала недоступно")
    spec = data.model_dump(mode="json")
    old = db.execute("SELECT * FROM imports WHERE token=%s", (key,)).fetchone()
    if old:
        if old["spec"] != spec:
            raise HTTPException(409, "Ключ уже использован для другого запроса")
        return old
    if data.version != source["version"]:
        raise HTTPException(409, "Настройки изменились. Проверьте сводку")
    row = db.execute(
        """INSERT INTO imports(source_id,token,spec,rules,source_version,grant_version,mode,lower_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *""",
        (
            data.source_id,
            key,
            Jsonb(spec),
            Jsonb(source["rules"]),
            source["version"],
            source["grant_version"],
            data.mode,
            source["high_water"],
        ),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Задание уже запущено")
    return row


@router.post("/imports")
def start(
    data: Import, user: Admin, db: DB, idempotency_key: str = Header(min_length=1, max_length=128)
):
    if data.mode == "live":
        raise HTTPException(422, "Включите постоянный опрос в источниках")
    return launch(db, data, idempotency_key)


@router.get("/imports")
def imports(user: Admin, db: DB):
    return db.execute("""SELECT i.*,s.title FROM imports i JOIN sources s ON s.id=i.source_id
                         ORDER BY i.id DESC LIMIT 200""").fetchall()


@router.get("/imports/{rid}")
def load(rid: int, user: Admin, db: DB):
    row = db.execute("SELECT * FROM imports WHERE id=%s", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "Задание недоступно")
    return row


class Action(Strict):
    action: Literal["pause", "resume", "cancel"]
    version: int


@router.post("/imports/{rid}/actions")
def action(rid: int, data: Action, user: Admin, db: DB):
    state = {"pause": "paused", "resume": "pending", "cancel": "cancelled"}[data.action]
    valid = {
        "pause": ["pending"],
        "resume": ["paused", "failed"],
        "cancel": ["pending", "paused", "failed"],
    }[data.action]
    if not db.execute(
        """UPDATE imports SET status=%s,version=version+1,updated=now(),reason=NULL,
        retries=0 WHERE id=%s AND version=%s AND status=ANY(%s)""",
        (state, rid, data.version, valid),
    ).rowcount:
        raise HTTPException(409, "Задание уже изменилось")
    return load(rid, user, db)


class Reconcile(Strict):
    confirmed: Literal[True]


@router.post("/jobs/{jid}/reconcile")
def resolve_cost(jid: int, data: Reconcile, user: Admin, db: DB):
    if not db.execute(
        """UPDATE jobs SET status='failed',reason='reviewed'
        WHERE id=%s AND status='reconcile'""",
        (jid,),
    ).rowcount:
        raise HTTPException(409, "Сверка недоступна")
    db.execute(
        """UPDATE usage SET status='reviewed',finished=coalesce(finished,now())
        WHERE job=%s AND status IN ('unknown','sending')""",
        (jid,),
    )
    audit(db, user, "reconcile", jid)
    return {"ok": True}


@router.post("/jobs/{jid}/retry")
def retry(jid: int, user: Admin, db: DB):
    row = db.execute(
        """UPDATE jobs SET status='pending',available_at=now(),finished_at=NULL,reason=NULL
        WHERE id=%s AND status IN ('failed','blocked') RETURNING *""",
        (jid,),
    ).fetchone()
    if not row:
        raise HTTPException(409, "Повтор недоступен")
    if row["kind"] == "download":
        db.execute(
            "UPDATE assets SET state='pending',reason=NULL WHERE id=%s", (row["payload"]["asset"],)
        )
    audit(db, user, "retry", jid)
    return {"ok": True}


@router.get("/jobs")
def jobs(user: Admin, db: DB, status: str | None = None, source_id: int | None = None):
    return db.execute(
        """SELECT id,kind,status,source_id,revision,reason,created_at,fence,available_at,
        finished_at,extract(epoch FROM coalesce(finished_at,now())-created_at) age FROM jobs
        WHERE (%s::text IS NULL OR status=%s) AND (%s::bigint IS NULL OR source_id=%s)
        ORDER BY id DESC LIMIT 200""",
        (status, status, source_id, source_id),
    ).fetchall()


class Audience(Strict):
    audience_id: str = Field(pattern="^[0-9a-f]{32}$")
    version: int = Field(ge=1, le=999999999)
    enable: bool


@router.post("/sources/{sid}/audience")
def audience(sid: int, data: Audience, user: Admin, db: DB):
    source = get_source(db, sid)
    prefix = "zarya:" + data.audience_id + ":"
    readers = [item for item in source["readers"] if not item.startswith(prefix)]
    if data.enable:
        needed = ["read", "brief"]
        if source["origin"] != "synthetic":
            needed += ["model", "openai"]
        if not all(allowed(source, p) for p in needed):
            raise HTTPException(403, "Проверьте настройки брифов Зари и отправки в OpenAI")
        readers.append(prefix + str(data.version))
    db.execute("UPDATE sources SET readers=%s WHERE id=%s", (readers, sid))
    db.execute(
        """UPDATE selections SET state='cancelled' WHERE %s=ANY(source_ids) AND
        owner_name LIKE %s""",
        (sid, "service:" + prefix + "%"),
    )
    audit(db, user, "audience_on" if data.enable else "audience_off", sid)
    return {"ok": True}
