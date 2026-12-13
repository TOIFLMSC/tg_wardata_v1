"""On-demand public Telegram channels. Only the reader accesses the account."""

import asyncio
import base64
import json
import time
from contextlib import suppress
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, StrictBool
from telethon import errors, functions, types, utils

from .api import DB, Admin
from .archive import Strict
from .protection import seal, unseal
from .rules import Analysis
from .sources import register

router = APIRouter(prefix="/v1/telegram/catalog")
CACHE = "telegram-catalog.dpapi"
WANTED = "telegram-catalog.request"
FAILURE = "telegram-catalog.failed"
OWNER = "telegram-catalog.owner"
TTL = 600


def belongs(rule, dialog, default_mute, now):
    def listed(peers):
        return any(
            isinstance(peer, types.InputPeerChannel) and peer.channel_id == dialog.entity.id
            for peer in peers
        )

    if listed(getattr(rule, "exclude_peers", ())):
        return False
    if listed(rule.include_peers) or listed(rule.pinned_peers):
        return True
    if not getattr(rule, "broadcasts", False):
        return False
    raw = dialog.dialog
    archived = raw.folder_id == 1
    mentioned = bool(raw.unread_mentions_count)
    if rule.exclude_archived and archived:
        return False
    if rule.exclude_read and not (raw.unread_mark or raw.unread_count or mentioned):
        return False
    until = raw.notify_settings.mute_until
    if until is None:
        until = default_mute
    return not (rule.exclude_muted and until and until > now and (archived or not mentioned))


def public_handles(entity):
    if (
        not isinstance(entity, types.Channel)
        or not entity.broadcast
        or (
            getattr(entity, "megagroup", False)
            or getattr(entity, "min", False)
            or entity.noforwards
            or entity.restricted
            or getattr(entity, "monoforum", False)
        )
    ):
        return []
    handles = [entity.username.lower()] if entity.username else []
    handles.extend(
        u.username.lower()
        for u in getattr(entity, "usernames", None) or ()
        if u.active and not getattr(u, "expired", False)
    )
    return handles


def avatar(channel):
    thumb = getattr(channel.photo, "stripped_thumb", None)
    if not thumb or len(thumb) < 3 or thumb[0] != 1:
        return None
    return "data:image/jpeg;base64," + base64.b64encode(utils.stripped_photo_to_jpg(thumb)).decode(
        "ascii"
    )


async def discover(client):
    unavailable = False
    default_mute = None
    try:
        filters = await client(functions.messages.GetDialogFiltersRequest())
        rules = [
            r
            for r in filters.filters
            if isinstance(r, (types.DialogFilter, types.DialogFilterChatlist))
        ]
        if any(getattr(r, "exclude_muted", False) for r in rules):
            settings = await client(
                functions.account.GetNotifySettingsRequest(types.InputNotifyBroadcasts())
            )
            default_mute = settings.mute_until
    except errors.FloodWaitError:
        raise
    except (errors.RPCError, OSError):
        rules = []
        unavailable = True
    now = datetime.now(UTC)
    channels = {}
    seen = set()
    async for dialog in client.iter_dialogs(ignore_migrated=True):
        entity = dialog.entity
        handles = public_handles(entity)
        if not handles or entity.left:
            continue
        key = str(entity.id)
        if key in channels:
            continue
        folders = ["archive"] if dialog.dialog.folder_id == 1 else []
        folders.extend(str(r.id) for r in rules if belongs(r, dialog, default_mute, now))
        seen.update(folders)
        channels[key] = {
            "external_id": key,
            "handle": handles[0],
            "title": entity.title,
            "folders": folders,
            "avatar": avatar(entity),
        }
    folders = [{"id": "archive", "title": "Архив"}] if "archive" in seen else []
    folders.extend({"id": str(r.id), "title": r.title.text} for r in rules if str(r.id) in seen)
    return {
        "items": list(channels.values()),
        "folders": folders,
        "folders_unavailable": unavailable,
    }


class Directory:
    """One demand flag, one encrypted snapshot per connected reader, outside backups."""

    def __init__(self, home, pool):
        self.home = home
        self.pool = pool
        self.client = None
        self.task = None
        self.ticket = None
        self.clear()

    def clear(self):
        for file in (OWNER, WANTED, CACHE, FAILURE):
            with suppress(OSError):
                (self.home / file).unlink(missing_ok=True)

    def tick(self, client):
        if client is not self.client:
            if self.task and not self.task.done():
                self.task.cancel()
                with suppress(asyncio.CancelledError):
                    self.client.loop.run_until_complete(self.task)
            self.clear()
            self.ticket = None
            self.client = client
            self.owner = uuid4().hex
            if client:
                (self.home / OWNER).write_text(self.owner, "ascii")
        if not client or (self.task and not self.task.done()):
            return
        cache = self.home / CACHE
        with suppress(OSError):
            if time.time() - cache.stat().st_mtime > TTL:
                cache.unlink(missing_ok=True)
        with suppress(OSError):
            ticket = (self.home / WANTED).stat().st_mtime_ns
            if ticket != self.ticket:
                self.ticket = ticket
                self.task = client.loop.create_task(self.load(client))

    async def load(self, client):
        pending = self.home / WANTED
        try:
            result = await self.fetch(client)
            seal(
                self.home / CACHE,
                json.dumps(dict(result, owner=self.owner, version=uuid4().hex), ensure_ascii=False),
            )
            (self.home / FAILURE).unlink(missing_ok=True)
            pending.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - mark a failed request once, even if the vault is full
            with suppress(OSError):
                pending.replace(self.home / FAILURE)

    async def fetch(self, client):
        from .reader import flood

        try:
            with self.pool.connection() as db:
                limit = db.execute(
                    "SELECT until_at FROM throttle WHERE key='telegram' AND until_at>now()"
                ).fetchone()
            if limit:
                result = {"retry_at": limit["until_at"].timestamp()}
            else:
                result = await asyncio.wait_for(discover(client), timeout=90)
        except errors.FloodWaitError as exc:
            with self.pool.connection() as db:
                flood(db, exc.seconds)
            result = {"retry_at": time.time() + exc.seconds}
        except Exception:  # noqa: BLE001 - never expose dialog metadata or partial lists
            result = {"failed": True}
        return result


def snapshot(request):
    link = request.app.state.telegram
    home = link.home
    if (
        link.status(request.cookies["wd"])["state"] not in {"connected", "manual"}
        or not (home / OWNER).is_file()
    ):
        raise HTTPException(409, "Подключите Telegram и дождитесь запуска чтения.")
    path = home / CACHE
    try:
        if time.time() - path.stat().st_mtime < TTL:
            data = json.loads(unseal(path))
            if data.pop("owner") == (home / OWNER).read_text("ascii"):
                return data
    except (OSError, ValueError, KeyError):
        pass
    return None


class Fetch(Strict):
    refresh: bool = False


@router.post("")
def catalog(data: Fetch, request: Request, user: Admin, db: DB):
    home = request.app.state.local.home
    pending = home / WANTED
    with suppress(FileNotFoundError):
        if time.time() - pending.stat().st_mtime > 105:
            raise HTTPException(
                503, "Нет ответа от процесса чтения. Проверьте подключение Telegram."
            )
        return {"loading": True}
    current = snapshot(request)
    if current and current.get("retry_at", 0) > time.time():
        raise HTTPException(
            429,
            f"Telegram просит подождать ещё {int(current['retry_at'] - time.time()) + 1} с. Затем обновите список.",
        )
    if not data.refresh and (home / FAILURE).exists():
        raise HTTPException(
            503, "Не удалось сохранить список. Проверьте место на диске и обновите список."
        )
    if not current or data.refresh or "retry_at" in current:
        pending.touch()
        return {"loading": True}
    if current.get("failed"):
        raise HTTPException(503, "Не удалось получить список каналов. Обновите список.")
    existing = {
        r["external_id"]
        for r in db.execute("SELECT external_id FROM sources WHERE origin='telegram'")
    }
    for item in current["items"]:
        item["added"] = item["external_id"] in existing
    return current


class Selection(Strict):
    text_analysis: StrictBool | None = None
    start: StrictBool = False
    save_media: StrictBool = False
    version: UUID
    ids: list[str] = Field(min_length=1, max_length=200)
    media_analysis: Analysis


@router.post("/add")
def add(data: Selection, request: Request, user: Admin, db: DB):
    current = snapshot(request)
    if (request.app.state.local.home / FAILURE).exists():
        raise HTTPException(409, "Обновите список каналов.")
    if not current or current["version"] != data.version.hex or "items" not in current:
        raise HTTPException(409, "Список изменился. Обновите его и проверьте выбор.")
    items = {r["external_id"]: r for r in current["items"]}
    if not set(data.ids) <= items.keys():
        raise HTTPException(409, "Канала нет в списке. Обновите его.")
    added = []
    for key in sorted(set(data.ids)):
        source = register(
            db,
            user,
            items[key] | {"origin": "telegram"},
            data.media_analysis,
            skip_existing=True,
            start=data.start,
            save_media=data.save_media,
            text_analysis=data.text_analysis,
        )
        if source:
            added.append(source["id"])
    return {"added": added, "skipped": len(set(data.ids)) - len(added)}
