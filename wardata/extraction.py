"""Literal evidence is validated against Unicode codepoints, before normalization."""

import re
from collections import Counter
from datetime import date, timedelta
from typing import Literal

from pydantic import Field, ValidationError

from .archive import Strict

MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
DATE = re.compile(
    r"\b(?:\d{4}-\d\d-\d\d|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+(?:"
    + "|".join(MONTHS)
    + r")(?:\s+\d{4})?|вчера|сегодня|завтра|(?:1[0-9]|20)\d{2})\b",
    re.IGNORECASE,
)
PERSON = re.compile(r"\b[А-ЯЁA-Z][а-яёa-z]{2,}(?:[- ][А-ЯЁA-Z][а-яёa-z]{2,}){1,2}\b")
TOKEN = re.compile(r"#?[\w-]+", re.UNICODE)
STOP = {
    "когда",
    "который",
    "было",
    "была",
    "были",
    "того",
    "чтобы",
    "после",
    "для",
    "как",
    "что",
    "это",
    "году",
    "года",
    "будет",
    "with",
    "this",
    "from",
    "the",
    "that",
}


def parse_date(raw, anchor):
    text = raw.casefold()
    precision = "day"
    basis = "explicit"
    month = day = None
    start = end = None
    try:
        if text in ("вчера", "сегодня", "завтра"):
            start = anchor + timedelta(days={"вчера": -1, "сегодня": 0, "завтра": 1}[text])
            basis = "relative"
        elif text.isdecimal() and len(text) == 4:
            precision = "year"
            start = date(int(text), 1, 1)
            end = date(int(text) + 1, 1, 1)
        elif "-" in text:
            start = date.fromisoformat(text)
        elif "." in text:
            d, m, y = map(int, text.split("."))
            start = date(y, m, d)
        else:
            d, m, *year = text.split()
            month = MONTHS.index(m) + 1
            day = int(d)
            value = date(int(year[0]) if year else 2000, month, day)
            if year:
                start = value
        if start and not end:
            end = start + timedelta(days=1)
    except (ValueError, IndexError, OverflowError):
        return None
    return {
        "raw": raw,
        "start": start.isoformat() if start else None,
        "end_exclusive": end.isoformat() if end else None,
        "precision": precision,
        "basis": basis,
        "month": month,
        "day": day,
    }


class Fact(Strict):
    field: Literal["names", "events", "topics", "terms", "dates"]
    value: str = Field(min_length=1, max_length=255)
    quote: str = Field(min_length=1, max_length=512)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    modality: Literal["reported", "planned", "denied", "uncertain"]


class Facts(Strict):
    facts: list[Fact] = Field(max_length=100)


class Observation(Strict):
    ocr: str = Field(max_length=4000)
    description: str = Field(max_length=1000)


def base(text, anchor):
    words = [t.casefold() for t in TOKEN.findall(text) if len(t) > 3 and t.casefold() not in STOP]
    lang = (
        "ru"
        if re.search("[А-Яа-яЁё]", text)
        else "en"
        if re.search("[A-Za-z]", text)
        else "unknown"
    )
    output = {
        "schema": "extraction.v1",
        "language": lang,
        "evidence": [],
        "names": [],
        "dates": [],
        "events": [],
        "topics": [],
        "terms": [w for w, _ in Counter(words).most_common(20)],
        "links": re.findall(r"https?://[^\s<>]+", text)[:20],
        "warnings": [],
    }

    def add(match):
        key = "b" + str(len(output["evidence"]))
        output["evidence"].append(
            {
                "id": key,
                "field": "body",
                "start": match.start(),
                "end": match.end(),
                "quote": match[0],
                "origin": "basic",
            }
        )
        return key

    for m in list(DATE.finditer(text))[:100]:
        parsed = parse_date(m[0], anchor)
        if parsed:
            parsed["evidence"] = [add(m)]
            output["dates"].append(parsed)
    for m in list(PERSON.finditer(text))[:100]:
        add(m)
        output["names"].append(m[0])
    for m in re.finditer(r"(?:[^!?\n.]|(?<=\d)\.(?=\d))+", text):
        if not re.search(
            r"\b(откр\w+|состо\w+|начал\w*|прош[её]л\w*|заверш\w*|объяв\w+|opened|started|announced)\b",
            m[0],
            re.IGNORECASE,
        ):
            continue
        if len(output["events"]) >= 40 or len(m[0]) > 512:
            continue
        modality = (
            "denied"
            if re.search(r"\b(не|нет|отмен\w+|not)\b", m[0], re.IGNORECASE)
            else "planned"
            if re.search(r"состоится|откро\w+|завтра|планир\w+|will", m[0], re.IGNORECASE)
            else "reported"
        )
        output["events"].append(
            {
                "label": m[0].strip(),
                "modality": modality,
                "evidence": [add(m)],
                "names": [n for n in output["names"] if n in m[0]],
                "dates": [d for d in output["dates"] if d["raw"] in m[0]],
            }
        )
    return output


def validate(data, text, anchor, offset=0):
    if (
        not isinstance(data, dict)
        or data.keys() != {"facts"}
        or not isinstance(data["facts"], list)
        or len(data["facts"]) > 100
    ):
        raise ValueError("schema")
    out = {
        "schema": "extraction.v1",
        "evidence": [],
        "warnings": [],
        "names": [],
        "events": [],
        "topics": [],
        "terms": [],
        "dates": [],
    }
    for i, raw in enumerate(data["facts"]):
        try:
            item = Fact.model_validate(raw, strict=True)
            if (
                item.end > len(text)
                or text[item.start : item.end] != item.quote
                or item.start >= item.end
            ):
                raise ValueError
            if item.field != "topics" and item.value.casefold() not in item.quote.casefold():
                raise ValueError
            key = f"m{offset}-{i}"
            value = item.value
            if item.field == "dates":
                value = parse_date(item.value, anchor)
                if value is None:
                    raise ValueError
                value["evidence"] = [key]
            if item.field == "events":
                value = {
                    "label": item.value,
                    "modality": item.modality,
                    "evidence": [key],
                    "names": PERSON.findall(item.quote),
                    "dates": [
                        d for m in DATE.finditer(item.quote) if (d := parse_date(m[0], anchor))
                    ],
                }
            out[item.field].append(value)
            out["evidence"].append(
                {
                    "id": key,
                    "field": "body",
                    "start": item.start + offset,
                    "end": item.end + offset,
                    "quote": item.quote,
                    "origin": "model",
                    "target": item.field,
                }
            )
        except (ValidationError, ValueError):
            out["warnings"].append(f"invalid_fact_{i}")
    return out
