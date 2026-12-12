"""Short-lived, recipient-scoped requests from the local research worker."""

import hashlib
import hmac
import re
import time

from fastapi import HTTPException

from .access import Actor, ledger, visible
from .local import read_key


def authenticate(request, body):
    if not re.fullmatch(
        r"/v1/(?:search|years|selections(?:/[0-9a-f-]{36}(?:/items(?:/\d+)?|/ack)?)?)",
        request.url.path,
    ):
        raise HTTPException(403, "Метод недоступен")
    home = request.app.state.local.home
    try:
        if not hmac.compare_digest(
            request.headers["authorization"], "Bearer " + read_key(home / "service")
        ):
            raise ValueError
        proof = request.headers["x-wardata-proof"]
        who, version, stamp, signature = proof.split(".")
        if (
            not re.fullmatch("[a-f0-9]{32}", who)
            or not re.fullmatch("[1-9][0-9]{0,8}", version)
            or abs(int(stamp) - time.time()) > 60
        ):
            raise ValueError
        path = request.url.path + ("?" + request.url.query if request.url.query else "")
        message = "\n".join(
            (
                "brief.v1",
                who,
                version,
                stamp,
                request.method,
                path,
                request.headers.get("idempotency-key", ""),
                hashlib.sha256(body).hexdigest(),
            )
        )
        expected = hmac.digest(read_key(home / "bridge").encode(), message.encode(), "sha256").hex()
        if not hmac.compare_digest(expected, signature):
            raise ValueError
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise HTTPException(401, "Недействительное подтверждение получателя") from exc
    service = Actor("service", f"zarya:{who}:{version}", int(version))
    with request.app.state.pool.connection() as db:
        ledger(db.local, db)
        scope, args = visible(service)
        scope = scope.replace(" AND NOT p.hidden", "")
        if not db.execute(f"SELECT 1 FROM sources s WHERE {scope} LIMIT 1", args).fetchone():
            raise HTTPException(403, "Получателю не назначено источников")
    return service
