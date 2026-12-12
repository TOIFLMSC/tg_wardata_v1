from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException, Request


@dataclass(frozen=True)
class Actor:
    role: str
    name: str
    version: int = 0


def actor(request: Request):
    user = request.state.user
    if not user:
        raise HTTPException(401, "Требуется вход")
    return user


def admin(request: Request):
    if actor(request).role != "admin":
        raise HTTPException(403, "Нужна роль администратора")
    return actor(request)


def allowed(source, permission):
    return (
        not source["revoked"]
        and permission in source["permissions"]
        and (source["valid_until"] is None or source["valid_until"] > datetime.now(UTC))
    )


def visible(user):
    clause = """NOT s.revoked AND 'read'=ANY(s.permissions)
        AND (s.valid_until IS NULL OR s.valid_until>clock_timestamp())"""
    args = []
    if user.role != "admin":
        clause += " AND NOT s.hidden AND NOT p.hidden AND %s=ANY(s.readers)"
        args.append(user.name)
    if user.role == "service":
        clause += " AND 'brief'=ANY(s.permissions)"
    return clause, args


def ledger(local, db):
    try:
        lines = (local.home / "revocations").read_text("ascii").splitlines()
        epoch = db.execute("SELECT epoch FROM settings").fetchone()["epoch"]
        if len(lines) != epoch or any(not x.isdecimal() for x in lines):
            raise ValueError
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Требуется сверка журнала отзывов") from exc
