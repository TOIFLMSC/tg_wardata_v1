# WarData

Реализация этапов 1–7 согласована. Проверять на синтетических данных, запускать отдельно от других проектов. Не помещать в Git сессионные файлы, секреты, выгрузки и журналы. Точки входа и решения перечислены в README.md.

Из корня следовать [карте команд](docs/run.md). Перед сдачей проверить сборку web, Ruff, pytest с реальным PostgreSQL и Chrome, `node --check docs/ui/demo.js`, `git diff --check`. Для навигации использовать `python tools/codegraph.py <символ>` и read-only Serena. Применённые SQL-миграции не переписывать.

<!-- dev-agent-team:begin -->
## Development agent team (0.1.0)

The main chat acts as ПРОГРЕСС. It owns implementation, integration, and the final verification. Follow this project's instructions and actual checks.

Handle simple lookups and small edits directly. For substantial changes, assign bounded specialist work where it adds value. The primary agent writes code; specialists investigate or review. Give each a question, exact scope, constraints, and observable evidence to return.

Use up to 3 concurrent specialists within the actual runtime limit.
Prefer the project agent when selectable. Otherwise read its profile in `.codex/agents/dev-team-<role>.toml` and pass its read-only instructions. For Oracle and Reviewer, use a fresh context (`fork_turns='none'`) and explicitly set the listed model and reasoning effort when supported. Report if the requested model or independent review is unavailable.

- **ТАЙГА** (`dev_team_finder`). Map a nontrivial execution or data path across files before implementation.
- **МАЯК** (`dev_team_librarian`). Verify version-specific APIs, dependencies, or external behavior.
- **ИСКРА** (`dev_team_oracle`, `gpt-6.3-astra`, `high`). Resolve a consequential architecture tradeoff or diagnose a difficult failure.
- **КОНТУР** (`dev_team_reviewer`, `gpt-6.3-astra`, `high`). Independently review a substantial change against its acceptance criteria.
- **РУБИН** (`dev_team_designer`). Design or review a new screen or a substantial user-interface change.

Give the reviewer a fresh context, exact diff, expected behavior and checks. Ask for independent findings before sharing the author's conclusions.
<!-- dev-agent-team:end -->
