import os
import shutil

from fastapi import HTTPException


def directory_bytes(root):
    total = 0
    with os.scandir(root) as files:
        for entry in files:
            try:
                if entry.is_dir(follow_symlinks=False):
                    total += directory_bytes(entry.path)
                else:
                    total += entry.stat(follow_symlinks=False).st_size
            except FileNotFoundError:
                continue
    return total


def capacity(db):
    quota = db.execute("SELECT quota FROM settings FOR UPDATE").fetchone()["quota"]
    try:
        root = db.local.home
        used = directory_bytes(root)
        disk = shutil.disk_usage(root).free
    except OSError as exc:
        raise HTTPException(507, "Недоступен каталог архива") from exc
    return {"quota": quota, "used": used, "disk_free": disk, "free": min(quota - used, disk)}


def require_space(db, size=0, reserve=512_000_000):
    if capacity(db)["free"] < size + reserve:
        raise HTTPException(507, "Достигнут резерв хранилища")
