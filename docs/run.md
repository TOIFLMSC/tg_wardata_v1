# Локальная установка

Нужны Python 3.12 x64, uv, Node 24, pnpm 11.25 и Chrome. Команды из корня. Зависимости и версии зафиксированы в pyproject.toml, web/package.json и lock-файлах. Проверки CI перечислены в .github/workflows/check.yml.

```powershell
uv sync --locked
pnpm.cmd --dir web install --frozen-lockfile
pnpm.cmd --dir web run build
uv run python -m wardata init
uv run python -m wardata seed
uv run python -m wardata api
```

Команда init создаёт закрытый каталог data и запускает отдельный PostgreSQL 18 на 127.0.0.1, порт 55437. Применяет новые миграции. Запускать обычным пользователем. Для другой установки до первого запуска задайте WARDATA_HOME и WARDATA_DB_PORT. Не выбирайте общий каталог. Нужен отдельный каталог на зашифрованном диске. По умолчанию квота 20 000 000 000 байт. Команда seed необязательна, создаёт одну учебную запись.

Откройте [архив](http://127.0.0.1:8741), выберите роль и вставьте соответствующий ключ из локального файла data/admin или data/reader. Не отправляйте его в чат. Завершите API сочетанием Ctrl+C, затем выполните `uv run python -m wardata stop`. Следующий запуск через init и api.

## Проверка

```powershell
uv run ruff check wardata tests tools
uv run ruff format --check wardata tests tools
pnpm.cmd --dir web run build
uv run python -m pytest -q
node --check docs/ui/demo.js
git diff --check
```

Тесты создают свои кластеры на свободных портах. Если системный каталог pytest заблокирован, укажите PYTEST_DEBUG_TEMPROOT на доступную локальную папку вне Git. Тест браузера использует установленный Chrome и собранный dist. На Windows проверены сборка, вход, просмотр публикации, телеметрия, восстановление и поиск в отдельной БД.

Для CodeGraph выполните `python tools/codegraph.py ingest`. Скрипт показывает определения и файлы с совпадениями по имени. Для точных ссылок используйте Serena 2.1, задайте SERENA_CLI или установите serena в PATH. Запуск `python tools/serena.py` изолирует служебный каталог и привязывает сервер к текущему checkout. Настройки путей локальных языковых серверов хранятся в .serena/project.local.yml вне Git.

## Копия

`uv run python -m wardata backup <новая-папка>` создаёт согласованный дамп и контрольную сумму. Сохраняйте в закрытом каталоге вне репозитория. Храните актуальный журнал data/revocations отдельно от копии. Для проверки выберите другой свободный порт и новый WARDATA_HOME, поместите туда актуальный revocations, выполните `uv run python -m wardata restore <папка-копии>`. Открывайте только доверенные копии. Доступ без журнала заблокирован. Ключи новой установки создаются заново. Сверьте число записей и контрольную фразу в поиске перед переключением.
