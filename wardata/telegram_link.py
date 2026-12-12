"""One temporary QR login in the API, one durable session owned by the reader."""

import asyncio
import json
import time
from contextlib import suppress
from pathlib import Path

import segno
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, SecretStr
from telethon import TelegramClient, errors
from telethon.sessions import StringSession

from .api import Admin
from .archive import Strict
from .protection import seal, unseal

APP = "telegram-app.dpapi"
SESSION = "telegram-user.dpapi"
LOGOUT = "telegram-logout"
RESETTABLE = {"unreadable", "unknown_key"}
MANUAL = "telegram-cli.active"
HEARTBEAT = "telegram-status.json"
router = APIRouter(prefix="/v1/telegram")


def make_client(home: Path, *, resume=False):
    app = json.loads(unseal(home / APP))
    session = StringSession(unseal(home / SESSION) if resume else None)
    return TelegramClient(
        session,
        app["api_id"],
        app["api_hash"],
        device_model="WarData · Windows",
        app_version="WarData 0.1",
        flood_sleep_threshold=0,
        request_retries=0,
        connection_retries=1,
        raise_last_call_error=True,
        receive_updates=True,
    )


def reader_state(home):
    try:
        info = json.loads((home / HEARTBEAT).read_text("ascii"))
        if (
            info["session"] == str((home / SESSION).stat().st_mtime_ns)
            and time.time() - info["at"] < 90
        ):
            return info["state"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return "waiting"


class Login:
    def __init__(self, home):
        self.home = home
        self.task = None
        self.owner = None
        self.password = None
        self.state = "idle"
        self.qr = None
        self.expires = None
        self.retry_at = 0

    def status(self, owner):
        with suppress(OSError):
            if time.time() - (self.home / MANUAL).stat().st_mtime < 90:
                return {"state": "manual"}
        if (self.home / SESSION).exists():
            state = reader_state(self.home)
            if (self.home / LOGOUT).exists() and state not in RESETTABLE | {"logout_failed"}:
                state = "disconnecting"
            return {"state": state}
        if not (self.home / APP).exists():
            return {"state": "unconfigured"}
        if self.owner and self.owner != owner:
            return {"state": "busy"}
        if self.state == "qr":
            return {"state": "qr", "image": self.qr, "expires": self.expires}
        if self.retry_at > time.time():
            return {"state": "limited", "retry": int(self.retry_at - time.time()) + 1}
        return {"state": self.state}

    def start(self, owner):
        if (
            self.task
            and not self.task.done()
            or self.status(owner)["state"] not in {"idle", "failed", "expired", "save_failed"}
        ):
            raise HTTPException(409, "Проверьте состояние подключения")
        self.owner = owner
        self.state = "starting"
        self.task = asyncio.create_task(self.login())

    def submit(self, owner, password):
        if owner != self.owner or self.password is None or self.password.done():
            raise HTTPException(409, "Повторите вход по QR")
        self.state = "checking"
        self.password.set_result(password)

    async def cancel(self, owner=None):
        if owner is not None and owner != self.owner:
            return
        if self.task and not self.task.done():
            if self.state != "saving":
                self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        if self.state != "save_failed":
            self.state = "idle"
        self.owner = self.password = self.qr = None

    async def verify_password(self, client):
        self.state = "password"
        while True:
            self.password = asyncio.get_running_loop().create_future()
            password = await self.password
            self.password = None
            try:
                return await client.sign_in(password=password.get_secret_value())
            except errors.PasswordHashInvalidError:
                self.state = "incorrect"
            finally:
                del password

    async def authorize(self, client):
        while True:
            qr = await client.qr_login()
            self.qr = segno.make_qr(qr.url, error="m").png_data_uri(scale=6, border=4)
            self.expires = qr.expires.isoformat()
            self.state = "qr"
            try:
                return await qr.wait()
            except TimeoutError:
                self.state = "refreshing"
                await asyncio.sleep(0.2)
            except errors.SessionPasswordNeededError:
                self.qr = None
                return await self.verify_password(client)
            finally:
                self.qr = None

    async def login(self):
        client = None
        try:
            async with asyncio.timeout(180):
                client = make_client(self.home)
                await client.connect()
                account = await self.authorize(client)
                if not account or account.bot:
                    raise ValueError
            self.state = "saving"
            pending = self.home / "telegram-pending.dpapi"
            try:
                saved = client.session.save()
                if not saved:
                    raise ValueError
                seal(pending, saved)
                # Hand off only after disconnect. Telegram rejects concurrent owners.
                await client.disconnect()
                (self.home / LOGOUT).unlink(missing_ok=True)
                pending.replace(self.home / SESSION)
                client = None
                self.state = "idle"
            except Exception:  # noqa: BLE001 - attempt revocation if local storage failed
                self.state = "save_failed"
            finally:
                with suppress(OSError):
                    pending.unlink(missing_ok=True)
        except TimeoutError:
            self.state = "expired"
        except errors.FloodWaitError as exc:
            self.retry_at = time.time() + exc.seconds
            self.state = "idle"
        except Exception:  # noqa: BLE001 - never log Telegram responses or login tokens
            self.state = "failed"
        finally:
            self.qr = self.password = None
            if client is not None:
                # A scan can succeed just before cancellation or a failed disk write.
                with suppress(Exception):
                    async with asyncio.timeout(10):
                        if self.state == "save_failed":
                            if not client.is_connected():
                                await client.connect()
                            await client.log_out()
                        elif client.is_connected() and await client.is_user_authorized():
                            self.state = "save_failed"
                            if await client.log_out():
                                self.state = "idle"
                with suppress(Exception):
                    await client.disconnect()
            self.owner = None


class Password(Strict):
    password: SecretStr = Field(min_length=1, max_length=512)


@router.get("")
async def status(request: Request, user: Admin):
    return request.app.state.telegram.status(request.cookies["wd"])


@router.post("/start")
async def start(request: Request, user: Admin):
    request.app.state.telegram.start(request.cookies["wd"])
    return {"ok": True}


@router.post("/password")
async def password(data: Password, request: Request, user: Admin):
    request.app.state.telegram.submit(request.cookies["wd"], data.password)
    return {"ok": True}


@router.post("/cancel")
async def cancel(request: Request, user: Admin):
    await request.app.state.telegram.cancel(request.cookies["wd"])
    return {"ok": True}


@router.post("/disconnect")
async def disconnect(request: Request, user: Admin):
    home = request.app.state.local.home
    if not (home / SESSION).exists() or request.app.state.telegram.status(request.cookies["wd"])[
        "state"
    ] in RESETTABLE | {"manual"}:
        raise HTTPException(409, "Нет сохранённого подключения")
    (home / LOGOUT).touch()
    return {"ok": True}


@router.post("/forget")
async def forget(request: Request, user: Admin):
    login = request.app.state.telegram
    if login.status(request.cookies["wd"])["state"] not in RESETTABLE:
        raise HTTPException(409, "Проверьте состояние подключения")
    (login.home / SESSION).unlink()
    (login.home / LOGOUT).unlink(missing_ok=True)
    return {"ok": True}
