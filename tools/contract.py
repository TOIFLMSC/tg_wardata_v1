"""Run the optional research client test against an isolated loopback archive."""

import argparse
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

import uvicorn

from wardata.api import create_app
from wardata.archive import seed
from wardata.local import Local


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run(root, checkout):
    instance = Local(root / "archive", port())
    try:
        instance.initialize()
        who = uuid4().hex
        with instance.pool() as pool, pool.connection() as db:
            seed(db)
            db.execute("UPDATE sources SET readers=ARRAY[%s]::text[]", ("zarya:" + who + ":2",))
        endpoint = port()
        config = instance.home / "client.json"
        config.write_text(
            json.dumps(
                {"directory": str(instance.home), "port": endpoint, "recipients": {"999/42/2": who}}
            )
        )
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(instance, monitor=False),
                host="127.0.0.1",
                port=endpoint,
                access_log=False,
                log_level="error",
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("API did not start")
            interpreter = checkout / (
                ".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python"
            )
            subprocess.run(
                [
                    interpreter,
                    "-m",
                    "pytest",
                    "-q",
                    "--tb=short",
                    "tests/test_wardata.py::test_two_services",
                ],
                cwd=checkout,
                env={
                    **os.environ,
                    "WARDATA_TEST_CONFIG": str(config),
                    "PYTEST_DEBUG_TEMPROOT": str(root),
                },
                check=True,
                timeout=120,
            )
            with instance.pool() as pool, pool.connection() as db:
                if db.execute("SELECT count(acknowledged) FROM received").fetchone()["count"] != 1:
                    raise RuntimeError("Delivery receipt missing")
        finally:
            server.should_exit = True
            thread.join(5)
    finally:
        if (instance.cluster / "postmaster.pid").exists():
            instance.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("trusted_client_checkout", type=Path)
    with tempfile.TemporaryDirectory() as temp:
        run(Path(temp), parser.parse_args().trusted_client_checkout.resolve())
