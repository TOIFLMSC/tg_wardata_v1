from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb
from pydantic import Field, StrictBool, model_validator

from .access import allowed
from .archive import Record, Strict

ZONE = ZoneInfo("Europe/Moscow")


class Analysis(Strict):
    photo: StrictBool
    video: StrictBool
    audio: StrictBool


class Rule(Strict):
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
        if self.since and self.through and self.since > self.through:
            raise ValueError("Дата окончания раньше начала")
        if any(
            not phrase.strip() or len(phrase) > 255
            for phrase in self.include + self.exclude + self.hide
        ):
            raise ValueError("Пустая или длинная фраза")
        return self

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
    updated = Rule.model_validate(old.model_dump() | changes.model_dump(exclude_unset=True))
    data = Jsonb(updated.model_dump(mode="json"))
    version = source["version"] + 1
    db.execute(
        "INSERT INTO rule_history(source_id,version,rules) VALUES(%s,%s,%s)",
        (source["id"], version, data),
    )
    db.execute("UPDATE sources SET version=%s,rules=%s WHERE id=%s", (version, data, source["id"]))
    disabled = [
        name for name, state in stages(source, updated).items() if state == "skipped_by_rule"
    ]
    db.execute(
        """UPDATE jobs SET status='skipped_by_rule',finished_at=now(),reason='policy'
        WHERE source_id=%s AND status IN ('pending','running') AND payload->>'stage'=ANY(%s)""",
        (source["id"], disabled),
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
