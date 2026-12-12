"""Import only Telegram application parameters from a local JSON file."""

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, Field

from wardata.local import Local
from wardata.protection import seal


class Application(BaseModel):
    api_id: int = Field(strict=True, ge=1, le=2147483647)
    api_hash: str = Field(pattern=r"^[a-fA-F0-9]{32}$", repr=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("application", type=Path)
    args = parser.parse_args()
    home = Local.current().home
    if not (home / "admin").is_file():
        parser.error("Сначала выполните wardata init")
    target = home / "telegram-app.dpapi"
    if target.exists() or (home / "telegram-user.dpapi").exists():
        parser.error("Telegram уже настроен")
    try:
        app = Application.model_validate(json.loads(args.application.read_text("utf-8-sig")))
        seal(target, app.model_dump_json())
    except (ValueError, OSError):
        raise SystemExit("Не удалось импортировать параметры Telegram") from None
    print("Параметры приложения Telegram сохранены и проверены в профиле Windows.")


if __name__ == "__main__":
    main()
