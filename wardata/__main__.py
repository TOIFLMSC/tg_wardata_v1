import argparse

from .local import Local


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "init",
            "start",
            "stop",
            "api",
            "seed",
            "sample",
            "backup",
            "restore",
            "reader",
            "telegram",
            "encoder",
            "worker",
            "serve",
            "shutdown",
            "doctor",
        ],
    )
    parser.add_argument("path", nargs="?")
    args = parser.parse_args()
    local = Local.current()
    match args.command:
        case "init":
            local.initialize()
        case "start":
            local.start()
        case "stop":
            local.stop()
        case "reader" | "telegram":
            from .reader import run_reader

            run_reader(local, args.command == "telegram")
        case "encoder":
            from .vision import install

            install(local)
        case "worker":
            from .worker import run

            run(local)
        case "api" | "serve" | "shutdown" | "doctor":
            from .runtime import api, doctor, managed, shutdown

            if args.command == "doctor":
                raise SystemExit(0 if doctor(local) else 1)
            {"api": api, "serve": managed, "shutdown": shutdown}[args.command](local)
        case "seed":
            from .archive import seed

            with local.pool() as pool, pool.connection() as db:
                seed(db)
        case "sample":
            from .metrics import sample

            with local.pool() as pool:
                sample(pool)
        case "backup" | "restore":
            from pathlib import Path

            from .backup import backup, restore

            if not args.path:
                parser.error("Нужен путь к копии")
            (backup if args.command == "backup" else restore)(local, Path(args.path).resolve())


if __name__ == "__main__":
    main()
