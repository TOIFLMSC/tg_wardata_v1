from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field, StrictBool, ValidationError, model_validator

from .access import allowed
from .archive import Record, Strict

ZONE = ZoneInfo("Europe/Moscow")


class Analysis(Strict):
    photo: StrictBool
    video: StrictBool
    audio: StrictBool


class Rule(Strict):
    # Earlier snapshots used one switch for text, embeddings and media.
    text_analysis: StrictBool | None = None
    save_media: StrictBool = False
    send_openai: StrictBool = False
    zarya: StrictBool = False
    share_reader: StrictBool = False
    media_analysis: Analysis = Analysis(photo=True, video=True, audio=True)
    include: list[str] = Field(default_factory=list, max_length=100)
    exclude: list[str] = Field(default_factory=list, max_length=100)
    kinds: list[Literal["text", "photo", "video", "audio", "file"]] = Field(default_factory=list)
    language: Literal["all", "ru", "en"] = "all"
    unknown: Literal["accept", "exclude", "review"] = "review"
    forwards: StrictBool = True
    enrich: StrictBool = True
    hide: list[str] = Field(default_factory=list)
    since: date | None = None
    through: date | None = None
    interval: int = Field(default=300, ge=30, le=86400)
    daily: int = Field(default=1000, ge=1, le=100000)

    @model_validator(mode="after")
    def bounds(self):
        if self.zarya and not self.send_openai:
            raise ValueError("Для брифов Зари включите передачу в OpenAI")
        if self.since and self.through and self.since > self.through:
            raise ValueError("Дата окончания раньше начала")
        if any(
            not phrase.strip() or len(phrase) > 255
            for phrase in self.include + self.exclude + self.hide
        ):
            raise ValueError("Пустая или длинная фраза")
        return self

    @property
    def analyze_text(self):
        return (
            self.send_openai and self.enrich if self.text_analysis is None else self.text_analysis
        )

    def decide(self, record: Record):
        posted = min(p.date for p in record.parts).astimezone(ZONE).date()
        if (self.since and posted < self.since) or (self.through and posted > self.through):
            return "date"
        if not self.forwards and record.forwarded:
            return "forward"
        kinds = {p.media["kind"] if p.media else "text" for p in record.parts}
        if self.kinds and kinds.isdisjoint(self.kinds):
            return "kind"
        body = "\n".join(p.text for p in record.parts).casefold()
        if any(x.casefold() in body for x in self.exclude):
            return "exclude"
        if self.include and not any(x.casefold() in body for x in self.include):
            return "missing"
        if self.language != "all" and record.language != self.language:
            if record.language:
                return "language"
            return self.unknown
        return "accept"


def local_settings(source):
    return (
        source["origin"] == "telegram"
        and not source["revoked"]
        and not source["basis"]
        and source["valid_until"] is None
        and (not source["permissions"] or source["managed_collection"])
    )


def permissions(rule):
    result = ["archive", "read"]
    if rule.save_media:
        result.append("media")
    if rule.save_media or rule.send_openai:
        result.extend(["model", "embedding"])
    elif rule.analyze_text:
        result.append("model")
    if rule.analyze_text:
        result.append("text_openai")
    if rule.send_openai:
        result.append("openai")
    if rule.zarya:
        result.append("brief")
    return result


def text_only(source, snapshot=None):
    if not local_settings(source):
        return False
    return not allowed(source, "media") or (
        snapshot is not None and not snapshot["rules"].get("save_media")
    )


def stages(source, rule):
    flags = rule.media_analysis
    result = {}
    for name, on in [
        ("text", True),
        ("embedding", True),
        ("photo", flags.photo),
        ("audio", flags.audio),
        ("video", flags.video),
        ("video_audio", flags.video and flags.audio),
        ("image_index", True),
    ]:
        if name == "text" and local_settings(source):
            result[name] = (
                "skipped_by_rule"
                if not rule.analyze_text
                else "pending"
                if allowed(source, "model")
                and (allowed(source, "text_openai") or allowed(source, "openai"))
                else "blocked_by_grant"
            )
            continue
        permission = "embedding" if name in {"image_index", "embedding"} else "model"
        if not allowed(source, permission) or (
            name not in {"text", "embedding"} and not allowed(source, "media")
        ):
            result[name] = "blocked_by_grant"
        elif not on or (not rule.enrich and name != "image_index"):
            result[name] = "skipped_by_rule"
        else:
            result[name] = "pending"
    return result


def update_rules(db, source, changes):
    old = Rule.model_validate(source["rules"])
    patch = changes.model_dump(exclude_unset=True)
    if patch.get("send_openai") is False:
        patch["zarya"] = False
    try:
        updated = Rule.model_validate(old.model_dump() | patch)
    except ValidationError as error:
        raise HTTPException(422, "Проверьте сочетание настроек канала") from error
    data = Jsonb(updated.model_dump(mode="json"))
    version = source["version"] + 1
    db.execute(
        "INSERT INTO rule_history(source_id,version,rules) VALUES(%s,%s,%s)",
        (source["id"], version, data),
    )
    db.execute("UPDATE sources SET version=%s,rules=%s WHERE id=%s", (version, data, source["id"]))
    stop_media = stop_external = False
    if local_settings(source) and allowed(source, "archive"):
        flags = permissions(updated)
        readers = [r for r in source["readers"] if updated.zarya and r.startswith("zarya:")]
        if updated.share_reader:
            readers.append("reader")
        db.execute(
            "UPDATE sources SET permissions=%s,readers=%s WHERE id=%s",
            (flags, readers, source["id"]),
        )
        removed = set(source["readers"]) - set(readers)
        if removed:
            db.execute(
                """UPDATE selections SET state='cancelled' WHERE %s=ANY(source_ids)
                   AND state IN ('ready','partial')
                   AND regexp_replace(owner_name,'^[^:]+:|:[0-9]+$', '', 'g')=ANY(%s)""",
                (source["id"], list(removed)),
            )
        stop_media = old.save_media and not updated.save_media
        stop_external = old.send_openai and not updated.send_openai
        source = source | {"permissions": flags}
    disabled = [
        name for name, state in stages(source, updated).items() if state == "skipped_by_rule"
    ]
    # Keep the lease during an outstanding charge. The worker must account
    # for the response (including a timeout) before finishing that attempt.
    if disabled or stop_media or stop_external:
        db.execute(
            """WITH stopped AS (
                UPDATE jobs j SET reason='policy',
                    status=CASE WHEN status='running' AND EXISTS (
                        SELECT 1 FROM usage u WHERE u.job=j.id AND u.status IN ('sending','unknown')
                    ) THEN 'running' ELSE 'skipped_by_rule' END
                WHERE source_id=%s AND status IN ('pending','running') AND (
                   payload->>'stage'=ANY(%s)
                   OR (%s AND payload->>'asset' IS NOT NULL)
                   OR (%s AND kind='enrich' AND payload->>'stage' NOT IN ('compress','preview','text')
                      AND (payload->>'model')::bigint IN
                         (SELECT id FROM model_versions WHERE provider='openai')))
                RETURNING id, fence, status, kind, payload
            ), closed AS (
                UPDATE attempts a SET finished=now(),result='policy' FROM stopped s
                WHERE s.status='skipped_by_rule' AND a.job_id=s.id AND a.fence=s.fence
            )
            UPDATE assets SET state='skipped_by_rule',reason='policy'
            WHERE state='pending' AND id IN (
              SELECT (payload->>'asset')::bigint FROM stopped WHERE kind='download')""",
            (source["id"], disabled, stop_media, stop_external),
        )
        db.execute(
            """UPDATE jobs SET finished_at=now(),lease_until=NULL
            WHERE source_id=%s AND status='skipped_by_rule' AND finished_at IS NULL""",
            (source["id"],),
        )
    return updated


class Import(Strict):
    source_id: int
    version: int
    mode: Literal["latest", "dates", "live"]
    count: int = Field(default=100, ge=1, le=1000000, strict=True)
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def validate_period(self):
        if self.mode == "dates" and (
            not self.start or not self.end or self.start > self.end or self.end == date.max
        ):
            raise ValueError("Нужны даты начала и окончания")
        return self

    def window(self):
        if self.mode != "dates":
            return None, None
        return tuple(
            datetime.combine(d, time.min, ZONE).astimezone(UTC)
            for d in [self.start, self.end + timedelta(days=1)]
        )
