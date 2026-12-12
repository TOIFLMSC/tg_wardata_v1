"""Local supervisor and an independent, content-free status probe."""

import json
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from urllib.request import ProxyHandler, build_opener

import psutil
from psycopg import connect

from .access import ledger
from .local import ROOT
from .metrics import health


def stopping(local):
    return bool(os.getenv("WARDATA_MANAGED")) and (local.home / "stop.request").exists()


def api(local):
    import uvicorn

    from .api import create_app

    server = uvicorn.Server(
        uvicorn.Config(
            create_app(local), host="127.0.0.1", port=8741, access_log=False, proxy_headers=False
        )
    )
    if os.getenv("WARDATA_MANAGED"):

        def observe():
            while not stopping(local):
                time.sleep(0.5)
            server.should_exit = True

        threading.Thread(target=observe, daemon=True).start()
    server.run()


def probe(local):
    result = {
        "checked": datetime.now(UTC).isoformat(),
        "api": False,
        "database": False,
        "collector": False,
    }
    try:
        http = build_opener(ProxyHandler({}))
        with http.open("http://127.0.0.1:8741/healthz", timeout=2) as response:
            result["api"] = json.load(response) == {"service": "wardata"}
    except (OSError, ValueError):
        result["api"] = False
    try:
        with connect(
            **(
                local.options()
                | {"connect_timeout": 2, "options": "-c statement_timeout=2500 -c timezone=UTC"}
            )
        ) as db:
            db.local = local
            ledger(local, db)
            status = health(db)
            result.update(
                database=True,
                collector=status["fresh"],
                alerts=[a["code"] for a in status["alerts"] if not a["resolved"]],
            )
            if status["critical_space"] and "disk" not in result["alerts"]:
                result["alerts"].append("disk")
            result.update(
                db.execute("""SELECT count(*) posts,
                (SELECT count(*) FROM jobs WHERE status='pending') pending,
                (SELECT quota FROM settings) quota FROM posts""").fetchone()
            )
    except Exception:  # noqa: BLE001 - watchdog reports dependency failure without details
        result["database"] = False
    return result


def write_status(local, report):
    temp = local.home / "runtime.tmp"
    temp.write_text(json.dumps(report), encoding="ascii")
    os.replace(temp, local.home / "runtime.json")


def start_child(name):
    env = {**os.environ, "WARDATA_MANAGED": "1"}
    return subprocess.Popen(
        [sys.executable, "-m", "wardata", name],
        env=env,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


@contextmanager
def manager_lock(local):
    # The handle survives PostgreSQL restarts and the OS releases it on exit.
    with (local.home / "manager.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
        else:
            yield True


def managed(local):
    local.prepare_home()
    with manager_lock(local) as acquired:
        if not acquired:
            raise RuntimeError("Уже запущено")
        flag = local.home / "stop.request"
        flag.unlink(missing_ok=True)
        local.initialize(prepared=True)
        if probe(local)["api"]:
            raise RuntimeError("API уже работает отдельно")
        children = {}
        starts = {}
        try:
            while not flag.exists():
                for name in ("api", "worker", "reader"):
                    child = children.get(name)
                    if (child is None or child.poll() is not None) and time.time() - starts.get(
                        name, 0
                    ) > 30:
                        starts[name] = time.time()
                        children[name] = start_child(name)
                status = probe(local)
                for name, child in children.items():
                    status[name + "_pid"] = child.pid if child.poll() is None else None
                status["manager"] = os.getpid()
                write_status(local, status)
                for _ in range(10):
                    if flag.exists():
                        break
                    time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            flag.touch()
            for child in children.values():
                child.wait()
            write_status(local, {"stopped": True})


def shutdown(local):
    with manager_lock(local) as acquired:
        if acquired:
            raise RuntimeError("Нет запущенного комплекта")
    while True:
        # A concurrent startup may have just cleared the previous stop marker.
        (local.home / "stop.request").touch()
        with manager_lock(local) as acquired:
            if acquired:
                if (local.cluster / "postmaster.pid").exists():
                    local.stop()
                return
        time.sleep(0.5)


def doctor(local):
    status = probe(local)
    try:
        path = local.home / "runtime.json"
        report = json.loads(path.read_text("ascii"))
        status["supervisor"] = bool(
            report.get("manager")
            and time.time() - path.stat().st_mtime < 45
            and psutil.pid_exists(report["manager"])
        )
        for name in ("worker", "reader"):
            pid = report.get(name + "_pid")
            status[name] = bool(status["supervisor"] and pid and psutil.pid_exists(pid))
    except (ValueError, OSError):
        status["supervisor"] = False
    print(json.dumps(status))
    return all(status.get(k) for k in ("database", "api", "collector", "reader", "worker"))
