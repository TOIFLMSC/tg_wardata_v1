"""Field predicates shared by ranked search and exhaustive snapshots."""

import re
import threading
import unicodedata
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import snowballstemmer
from pydantic import Field, field_validator, model_validator
from rapidfuzz.distance import DamerauLevenshtein

from .archive import Strict

FIELDS = (
    "body",
    "caption",
    "names",
    "topics",
    "terms",
    "events",
    "dates",
    "description",
    "ocr",
    "transcript",
)
LETTERS = dict(
    zip(
        "абвгдежзийклмнопрстуфхцчшщъыьэюя",
        [
            "a",
            "b",
            "v",
            "g",
            "d",
            "e",
            "zh",
            "z",
            "i",
            "y",
            "k",
            "l",
            "m",
            "n",
            "o",
            "p",
            "r",
            "s",
            "t",
            "u",
            "f",
            "kh",
            "ts",
            "ch",
            "sh",
            "shch",
            "'",
            "y",
            "'",
            "e",
            "yu",
            "ya",
        ],
        strict=True,
    )
)
TOKEN = re.compile(r"\w+")
LOCAL = threading.local()


def norm(text):
    return unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")


def latin(text):
    return "".join(LETTERS.get(c, c) for c in text)


def stem(token):
    if not hasattr(LOCAL, "ru"):
        LOCAL.ru = snowballstemmer.stemmer("russian")
        LOCAL.en = snowballstemmer.stemmer("english")
    return (LOCAL.ru if re.search("[а-я]", token) else LOCAL.en).stemWord(token)


def strings(fields):
    for field in FIELDS:
        value = fields.get(field, [])
        if isinstance(value, str):
            if value:
                yield field, value
            continue
        parts = [
            v if isinstance(v, str) else v.get("text", v.get("raw", v.get("label", "")))
            for v in value
        ]
        if parts:
            yield field, "\n".join(parts)


def index(db, projection, fields):
    rows = []
    for field, text in strings(fields):
        value = norm(text)
        rows.append(
            (
                projection,
                field,
                value,
                latin(value),
                sorted({stem(w) for w in TOKEN.findall(value) if len(w) <= 128}),
            )
        )
    if not rows:
        rows = [(projection, "body", "", "", [])]
    with db.cursor() as cur:
        cur.executemany(
            """INSERT INTO segments VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", rows
        )


def rebuild(db):
    for row in db.execute("""SELECT id,fields FROM projections x
        WHERE NOT EXISTS (SELECT 1 FROM segments WHERE projection=x.id)""").fetchall():
        index(db, row["id"], row["fields"])


class Window(Strict):
    start: date = Field(alias="from")
    until: date

    @model_validator(mode="after")
    def check(self):
        if self.start >= self.until:
            raise ValueError("period")
        return self


class Scope(Strict):
    source_ids: list[int] = Field(default_factory=list, max_length=1000)
    zone: str = "Europe/Moscow"
    date_field: Literal["published", "event", "mentioned"] = "published"
    dates: list[Window] = Field(default_factory=list, max_length=200)
    published_window: Window | None = None
    languages: list[str] = Field(default_factory=list)
    media_types: list[str] = Field(default_factory=list)
    topic_ids: list[str] = Field(default_factory=list)
    entity_ids: list[str] = Field(default_factory=list)
    processing_state: list[str] = Field(default_factory=list)

    @field_validator("zone")
    @classmethod
    def zone_exists(cls, v):
        try:
            ZoneInfo(v)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("zone") from exc
        return v


class Match(Strict):
    kind: Literal["all", "exact", "lexical", "contextual"] = "lexical"
    text: str = Field(default="", max_length=1024)
    fields: list[str] = Field(default_factory=lambda: list(FIELDS))
    expand: list[
        Literal["morphology", "approved_aliases", "typos", "transliteration", "prefix"]
    ] = Field(
        default_factory=lambda: [
            "morphology",
            "approved_aliases",
            "typos",
            "transliteration",
            "prefix",
        ]
    )
    operator: Literal["all", "any"] = "all"
    exclude: list[str] = Field(default_factory=list, max_length=50)
    same_event: bool = False
    modality: Literal["reported", "planned", "denied", "uncertain"] | None = None

    @field_validator("fields")
    @classmethod
    def fields_valid(cls, v):
        if not v or set(v) - set(FIELDS):
            raise ValueError("fields")
        return v


class Query(Strict):
    mode: Literal["selection", "ranked"] = "selection"
    scope: Scope = Field(default_factory=Scope)
    match: Match = Field(default_factory=Match)
    text: str = Field(default="", max_length=1024)
    limit: int = Field(default=30, ge=1, le=100)
    sort: Literal["relevance", "published_asc", "published_desc"] = "relevance"
    page_size: int = Field(default=50, ge=1, le=100)

    @model_validator(mode="after")
    def legacy(self):
        if self.text:
            self.match.text = self.text
        if self.match.same_event and (
            self.scope.date_field != "event" or self.match.kind == "contextual"
        ):
            raise ValueError("same_event requires event dates")
        return self


def overlaps(value, windows):
    if not windows:
        return True
    if not value.get("start") or not value.get("end_exclusive"):
        return None
    start = date.fromisoformat(value["start"])
    end = date.fromisoformat(value["end_exclusive"])
    for w in windows:
        if start < w.until and end > w.start:
            if (w.until - w.start).days == 1 and value.get("precision") not in {"day", "range"}:
                return None
            return True
    return False


def evaluate_dates(values, windows):
    if not windows:
        return True
    results = [overlaps(v, windows) for v in values]
    return True if True in results else None if not results or None in results else False


def expansions(db, match):
    words = TOKEN.findall(norm(match.text))
    variants = [{w} for w in words]
    if "approved_aliases" in match.expand:
        for row in db.execute("SELECT kind,canonical,aliases FROM lexicon WHERE active"):
            if row["kind"] not in match.fields and not set(match.fields) & {"body", "caption"}:
                continue
            group = {norm(name) for name in [row["canonical"], *row["aliases"]]}
            if norm(match.text) in group and len(words) > 1:
                return [group]
            for i, word in enumerate(words):
                if word in group:
                    variants[i].update(group)
    return variants


WEIGHTS = {
    "exact": 10,
    "token": 9,
    "alias": 8,
    "morphology": 7,
    "prefix": 6,
    "transliteration": 5,
    "typo": 4,
    "semantic": 3,
}


def reason(value, variants, match):
    tokens = TOKEN.findall(value)
    for word in variants:
        if word in tokens or (" " in word and word in value):
            return "token" if word in TOKEN.findall(norm(match.text)) else "alias"
        for token in tokens:
            if len(word) >= 3 and "morphology" in match.expand and stem(token) == stem(word):
                return "morphology" if word in TOKEN.findall(norm(match.text)) else "alias"
            if "prefix" in match.expand and token.startswith(word):
                return "prefix"
            if "transliteration" in match.expand and latin(token) == latin(word):
                return "transliteration"
            if (
                len(word) >= 4
                and "typos" in match.expand
                and (
                    DamerauLevenshtein.distance(word, token, score_cutoff=1) <= 1
                    or (
                        "morphology" in match.expand
                        and len(stem(word)) >= 4
                        and DamerauLevenshtein.distance(stem(word), stem(token), score_cutoff=1)
                        <= 1
                    )
                )
            ):
                return "typo"
    return None


def lexical(fields, match, variants):
    if match.kind == "all" or not match.text.strip():
        return []
    entries = [(f, norm(v)) for f, v in strings(fields) if f in match.fields]
    if match.kind == "exact":
        for key, text in strings(fields):
            if key in match.fields and any(
                (" " + " ".join(TOKEN.findall(match.text.casefold())) + " ")
                in (" " + " ".join(TOKEN.findall(line.casefold())) + " ")
                for line in text.splitlines()
            ):
                return [{"field": key, "value": match.text, "via": "exact"}]
        return None
    matched = []
    for group in variants:
        best = None
        for key, text in entries:
            via = reason(text, sorted(group), match)
            if via and (not best or WEIGHTS[via] > WEIGHTS[best["via"]]):
                best = {"field": key, "value": match.text, "via": via}
        if best:
            matched.append(best)
        elif match.operator == "all":
            return None
    return matched or None


def evaluate(row, query, variants):
    fields = row["fields"]
    match = query.match
    scope = query.scope
    if any(norm(term) in norm(text) for term in match.exclude for _, text in strings(fields)):
        return "no", []
    possible = False
    if scope.date_field == "event" or match.modality or match.same_event:
        events = fields.get("events", [])
        valid = []
        for event in events:
            if match.modality and event.get("modality") != match.modality:
                continue
            status = evaluate_dates(
                event.get("dates", []), scope.dates if scope.date_field == "event" else []
            )
            if status is None:
                possible = True
            if status:
                valid.append(event)
        if not valid:
            return ("uncertain" if possible or not events else "no"), []
        if match.same_event:
            for event in valid:
                entry = {"names": event.get("names", []), "events": [event], "body": event["label"]}
                result = lexical(entry, match, variants)
                if result is not None:
                    if not result:
                        result = [{"field": "events", "value": event["label"], "via": "event"}]
                    result[0]["event"] = {k: event.get(k) for k in ("label", "modality", "dates")}
                    return "yes", result
            return ("uncertain" if possible else "no"), []
    if scope.date_field == "mentioned":
        status = evaluate_dates(fields.get("dates", []), scope.dates)
        if not status:
            return ("no" if status is False else "uncertain"), []
    if match.kind == "contextual":
        if row.get("similarity") is None:
            return "uncertain", []
        if row["similarity"] >= 0.45:
            return "yes", [
                {
                    "field": "body",
                    "via": "semantic",
                    "value": match.text,
                    "score": row["similarity"],
                }
            ]
        return "no", []
    result = lexical(fields, match, variants)
    if result is not None:
        return "yes", result
    kinds = [p["media"]["kind"] for p in row["parts"] if p.get("media")]
    ready = [l["stage"] for l in fields.get("layers", []) if l["state"] == "ready"]
    for kind, stage, field in [
        ("photo", "photo", "ocr"),
        ("video", "video", "ocr"),
        ("photo", "photo", "description"),
        ("video", "video", "description"),
        ("audio", "audio", "transcript"),
        ("video", "video_audio", "transcript"),
    ]:
        if field in match.fields and kinds.count(kind) > ready.count(stage):
            return "uncertain", []
    if (
        set(match.fields) & {"events", "dates", "names", "topics", "terms"}
        and "language" not in fields
    ):
        return "uncertain", []
    return "no", []
