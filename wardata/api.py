import asyncio
import logging
import secrets
import time
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import archive, metrics
from .access import Actor, actor, admin, ledger
from .local import ROOT, read_key


async def collect(pool):
    while True:
        try:
            from .storage import cleanup

            await asyncio.to_thread(metrics.sample, pool)
            await asyncio.to_thread(cleanup, pool)
        except Exception as exc:  # noqa: BLE001 - isolate collector from API
            logging.getLogger(__name__).warning("Сборщик приостановлен (%s)", type(exc).__name__)
        await asyncio.sleep(60 - time.time() % 60)


def connection(request: Request):
    with request.app.state.pool.connection() as db:
        ledger(request.app.state.local, db)
        yield db


DB = Annotated[object, Depends(connection, scope="function")]
User = Annotated[Actor, Depends(actor)]
Admin = Annotated[Actor, Depends(admin)]


class Login(archive.Strict):
    role: Literal["admin", "reader"]
    password: str


def create_app(local, monitor=True):
    from . import catalog, telegram_link

    pool = local.pool()
    sessions = {}

    @asynccontextmanager
    async def life(app):
        with pool:
            if monitor:
                task = asyncio.create_task(collect(pool))
            try:
                yield
            finally:
                await app.state.telegram.cancel()
                if monitor:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.pool = pool
    app.state.local = local
    app.state.telegram = telegram_link.Login(local.home)
    app.include_router(telegram_link.router)
    app.include_router(catalog.router)

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return JSONResponse(
            {"detail": "Проверьте поля запроса", "fields": [x["loc"] for x in exc.errors()]}, 422
        )

    @app.middleware("http")
    async def secure(request, call_next):
        request.state.user = None
        if request.url.path.startswith("/v1/"):
            if request.method not in {"GET", "HEAD"} and (
                request.headers.get("x-wardata") != "1"
                or (
                    "origin" in request.headers
                    and request.headers["origin"] != str(request.base_url).rstrip("/")
                )
            ):
                return JSONResponse({"detail": "Недопустимый источник запроса"}, 403)
            token = request.cookies.get("wd")
            if "authorization" in request.headers:
                from .bridge import authenticate

                try:
                    request.state.user = await asyncio.to_thread(
                        authenticate, request, await request.body()
                    )
                except HTTPException as exc:
                    return JSONResponse({"detail": exc.detail}, exc.status_code)
            elif token in sessions:
                user, expires = sessions[token]
                if expires > time.monotonic():
                    request.state.user = user
                else:
                    sessions.pop(token, None)
        started = time.perf_counter()

        def failed_query():
            from .search import log_query

            try:
                with pool.connection(timeout=0.2) as db:
                    log_query(db, "failed", started, None, "error")
            except Exception:  # noqa: BLE001 - preserve application response
                return

        response = None
        try:
            response = await call_next(request)
        finally:
            if (
                (response is None or response.status_code >= 500)
                and request.state.user
                and request.url.path in {"/v1/search", "/v1/selections", "/v1/similar"}
            ):
                await asyncio.to_thread(failed_query)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; img-src 'self' blob: data:",
            }
        )
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.get("/healthz")
    def readiness():
        return {"service": "wardata"}

    @app.post("/v1/login")
    def login(data: Login, response: Response, db: DB):
        try:
            expected = read_key(local.home / data.role)
        except (ValueError, OSError) as exc:
            raise HTTPException(503, "Проверьте файл ключа") from exc
        if not secrets.compare_digest(data.password.encode(), expected.encode()):
            raise HTTPException(401, "Неверная роль или ключ")
        from .capacity import require_space

        require_space(db, reserve=64_000_000)
        token = secrets.token_urlsafe(32)
        sessions[token] = (Actor(data.role, data.role), time.monotonic() + 3600 * 8)
        response.set_cookie("wd", token, httponly=True, samesite="strict", max_age=3600 * 8)
        db.execute("INSERT INTO audit(actor,action,result) VALUES(%s,'login','ok')", (data.role,))
        return {"role": data.role}

    @app.post("/v1/logout")
    async def logout(request: Request, response: Response):
        cookie = request.cookies.get("wd")
        if cookie and cookie in sessions:
            sessions.pop(cookie, None)
            await app.state.telegram.cancel(cookie)
        response.delete_cookie("wd")

    @app.get("/v1/me")
    def me(user: User):
        return {"role": user.role}

    from .selections import router as retrieval

    app.include_router(retrieval)
    from .similar import router as photos

    app.include_router(photos)

    @app.get("/v1/posts/{pid}")
    def detail(
        pid: int, user: User, db: DB, revision: int | None = None, projection: int | None = None
    ):
        return archive.detail(db, user, pid, revision, projection)

    @app.get("/v1/telemetry/health")
    def health(user: Admin, db: DB):
        return metrics.health(db)

    @app.get("/v1/telemetry/series")
    def series(
        user: Admin, db: DB, hours: int = 1, stage: str | None = None, model: str | None = None
    ):
        if hours not in (1, 24, 168, 720):
            raise HTTPException(422, "Неизвестный период")
        return metrics.series(db, hours, stage, model)

    from .sources import router

    app.include_router(router)
    from .storage import router as files

    app.include_router(files)
    from .models import router as models

    app.include_router(models)
    if (ROOT / "web/dist").is_dir():
        app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True))
    return app
