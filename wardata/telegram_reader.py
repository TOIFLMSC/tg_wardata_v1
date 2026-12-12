"""Hand-off from QR login. Only the single reader opens the saved Telegram session."""

import json
import time
from contextlib import suppress

from telethon import errors

from .telegram_link import HEARTBEAT, LOGOUT, SESSION, make_client


class LinkedReader:
    def __init__(self, home, pool, register):
        self.home = home
        self.pool = pool
        self.register = register
        self.client = None
        self.next_try = 0
        self.last = 0

    def publish(self, state):
        now = time.time()
        if state == "connected" and now - self.last < 10:
            return
        data = {"at": now, "state": state, "session": str((self.home / SESSION).stat().st_mtime_ns)}
        temp = self.home / (HEARTBEAT + ".tmp")
        temp.write_text(json.dumps(data), encoding="ascii")
        temp.replace(self.home / HEARTBEAT)
        self.last = now if state == "connected" else 0

    def close(self):
        if self.client:
            with suppress(Exception):
                self.client.disconnect()
            self.client = None
        self.last = 0

    def forget(self):
        self.close()
        (self.home / SESSION).unlink(missing_ok=True)
        (self.home / HEARTBEAT).unlink(missing_ok=True)
        (self.home / LOGOUT).unlink(missing_ok=True)
        self.next_try = 0

    def poll(self):
        if not (self.home / SESSION).is_file() or time.monotonic() < self.next_try:
            return None
        logout = (self.home / LOGOUT).exists()
        try:
            if not self.client or not self.client.is_connected():
                self.close()
                self.publish("connecting")
                try:
                    self.client = make_client(self.home, resume=True)
                except (OSError, ValueError, KeyError, TypeError):
                    self.next_try = time.monotonic() + 30
                    self.publish("unreadable")
                    return None
                self.client.connect()
                if not self.client.get_me():
                    self.forget()
                    return None
                self.register(self.client, self.pool)
            if logout:
                if not self.client.log_out():
                    raise OSError("logout")
                self.forget()
                return None
            self.publish("connected")
            return self.client
        except errors.AuthKeyNotFound:
            self.close()
            self.next_try = time.monotonic() + 30
            self.publish("unknown_key")
        except (errors.UnauthorizedError, errors.AuthKeyDuplicatedError):
            self.forget()
        except Exception as exc:  # noqa: BLE001 - keep synthetic reads available
            self.close()
            self.next_try = time.monotonic() + max(30, getattr(exc, "seconds", 0))
            self.publish("logout_failed" if logout else "offline")
        return None
