import hashlib
import json
import os

from psycopg import connect

from .access import ledger


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def credentials(local):
    return {
        **os.environ,
        "PGPASSWORD": local.options()["password"],
        "PGHOST": "127.0.0.1",
        "PGPORT": str(local.port),
        "PGUSER": "archive",
        "PGDATABASE": "wardata",
    }


def backup(local, path):
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    with connect(**local.options()) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        db.execute("SELECT pg_advisory_xact_lock_shared(81237)")
        ledger(local, db)
        snapshot = db.execute("SELECT pg_export_snapshot() id").fetchone()["id"]
        local.run(
            "pg_dump",
            "-Fc",
            "-n",
            "public",
            "-n",
            "monitor",
            "--snapshot",
            snapshot,
            "-f",
            path / "archive.dump",
            env=credentials(local),
        )
        manifest = {"archive.dump": checksum(path / "archive.dump")}
        (path / "manifest.json").write_text(json.dumps(manifest), encoding="ascii")


def restore(local, path):
    if local.cluster.exists():
        raise ValueError("Для восстановления нужен новый каталог данных")
    manifest = json.loads((path / "manifest.json").read_text("ascii"))
    if checksum(path / "archive.dump") != manifest["archive.dump"]:
        raise ValueError("Копия повреждена")
    if not (local.home / "revocations").is_file():
        raise ValueError("Нужен независимый журнал отзывов")
    local.initialize(schema=False)
    toc = local.run("pg_restore", "-l", path / "archive.dump", capture_output=True).stdout
    # The fresh cluster already owns public, including vector and pg_trgm.
    objects = local.home / "restore.list"
    objects.write_bytes(
        b"\n".join(
            line
            for line in toc.splitlines()
            if b" SCHEMA - public " not in line and b" COMMENT - SCHEMA public " not in line
        )
        + b"\n"
    )
    local.run(
        "pg_restore",
        "--no-owner",
        "-L",
        objects,
        "--no-privileges",
        "--single-transaction",
        "-d",
        "wardata",
        path / "archive.dump",
        env=credentials(local),
    )
    local.initialize()
    from .revocations import verify

    with connect(**local.options()) as db:
        verify(local, db, replay=True)
    with connect(**local.options()) as db:
        ledger(local, db)
