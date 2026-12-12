"""Local installation. No system service and no shared database credentials."""

import os
import re
import secrets
import subprocess
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

from psycopg import connect, sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

ROOT = Path(__file__).resolve().parents[1]
PG = Path(find_spec("embedded_postgres").origin).parent / "pginstall" / "bin"
SUFFIX = ".exe" if os.name == "nt" else ""


def secret(path):
    if not path.exists():
        with path.open("x", encoding="ascii") as f:
            os.chmod(path, 0o600)
            f.write(secrets.token_urlsafe(36))
    return read_key(path)


def read_key(path):
    value = path.read_text("ascii").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{48}", value):
        raise ValueError("Повреждён локальный ключ")
    return value


@dataclass(frozen=True)
class Local:
    home: Path
    port: int = 55437

    @classmethod
    def current(cls):
        return cls(
            Path(os.getenv("WARDATA_HOME", ROOT / "data")).resolve(),
            int(os.getenv("WARDATA_DB_PORT", "55437")),
        )

    @property
    def cluster(self):
        return self.home / "postgres"

    def run(self, tool, *args, **kw):
        return subprocess.run(
            [PG / (tool + SUFFIX), *args],
            check=True,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **kw,
        )

    def options(self, su=False, dbname="wardata"):
        role = "bootstrap" if su else "archive"
        return {
            "host": "127.0.0.1",
            "port": self.port,
            "user": role,
            "password": read_key(self.home / role),
            "dbname": dbname,
            "connect_timeout": 4,
            "row_factory": dict_row,
            "options": "-c timezone=UTC",
            "sslmode": "disable",
        }

    def prepare_home(self):
        if (
            self.home.exists()
            and not (self.home / "bootstrap").exists()
            and any(p.name != "revocations" for p in self.home.iterdir())
        ):
            raise ValueError("Укажите отдельный пустой каталог данных WarData")
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "nt":
            import getpass

            subprocess.run(
                [
                    "icacls",
                    self.home,
                    "/inheritance:r",
                    "/grant:r",
                    getpass.getuser() + ":(OI)(CI)F",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        for key in ["bootstrap", "archive", "admin", "reader", "service", "signing", "bridge"]:
            secret(self.home / key)

    def initialize(self, schema=True, *, prepared=False):
        if not prepared:
            self.prepare_home()
        if not (self.cluster / "PG_VERSION").exists():
            self.run(
                "initdb",
                "-D",
                self.cluster,
                "--locale=C",
                "--encoding=UTF8",
                "--auth=scram-sha-256",
                "-U",
                "bootstrap",
                f"--pwfile={self.home / 'bootstrap'}",
            )
            with (self.cluster / "postgresql.conf").open("a", encoding="ascii") as f:
                f.write(
                    f"\nlisten_addresses = '127.0.0.1'\nport = {self.port}\n"
                    "log_statement = 'none'\nlog_min_error_statement = 'panic'\n"
                    "log_parameter_max_length_on_error = 0\nmax_wal_size = '256MB'\n"
                )
                if os.name != "nt":
                    f.write("unix_socket_directories = ''\n")
            (self.home / "revocations").touch(exist_ok=True)
        self.start()
        with connect(**self.options(True, "postgres"), autocommit=True) as db:
            if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='archive'").fetchone():
                db.execute(
                    sql.SQL("CREATE ROLE archive LOGIN PASSWORD {}").format(
                        sql.Literal(self.options()["password"])
                    )
                )
            if not db.execute("SELECT 1 FROM pg_database WHERE datname='wardata'").fetchone():
                db.execute("CREATE DATABASE wardata OWNER archive")
        with connect(**self.options(True)) as db:
            db.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
            db.execute("CREATE EXTENSION IF NOT EXISTS vector")
            db.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        with connect(**self.options()) as db:
            if schema:
                migrate(db)
                from .retrieval import rebuild

                rebuild(db)

    def start(self):
        try:
            self.run("pg_ctl", "-D", self.cluster, "status", stdout=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            self.run("pg_ctl", "-D", self.cluster, "-w", "-l", self.home / "postgres.log", "start")

    def stop(self):
        self.run("pg_ctl", "-D", self.cluster, "-w", "-m", "fast", "stop")

    def pool(self):
        return ConnectionPool(
            kwargs=self.options(),
            configure=lambda db: setattr(db, "local", self),
            min_size=1,
            max_size=10,
            timeout=5,
            open=False,
            check=ConnectionPool.check_connection,
        )


def migrate(db):
    import hashlib

    db.execute("SELECT pg_advisory_xact_lock(128003)")
    db.execute("CREATE TABLE IF NOT EXISTS migrations(name text PRIMARY KEY, digest text NOT NULL)")
    for path in sorted((ROOT / "migrations").glob("*.sql")):
        script = path.read_text("utf8")
        digest = hashlib.sha256(script.encode()).hexdigest()
        row = db.execute("SELECT digest FROM migrations WHERE name=%s", (path.name,)).fetchone()
        if row:
            if row["digest"] != digest:
                raise RuntimeError(f"Изменилась применённая миграция {path.name}")
            continue
        db.execute(script)
        db.execute("INSERT INTO migrations VALUES(%s,%s)", (path.name, digest))
