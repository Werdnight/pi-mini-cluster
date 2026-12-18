# `.env` грузится в окружение рецептов: `just` не падает, если файла нет.
set dotenv-load

# Инструменты приходят из зафиксированной группы `dev` в pyproject.toml, а не
# из `uvx`: «плавающая» версия однажды сломает проверку в день, когда
# репозиторий не менялся.

# Стиль: линтер и форматтер, оба из lock-файла.
style:
    uv run ruff check . && uv run ruff format --check .

# Типы: интерпретатор 3.12 — тот же, что в образе.
type:
    uv run ty check .

# Юнит-тесты: разбиение на части и проверка входных данных, без базы.
test:
    uv run python -m unittest discover -s tests -v

# Локальный форматтер: то, что `style` проверяет.
format:
    uv run ruff check . --fix && uv run ruff format .

# --- стек ---

build:
    docker compose build

# Холодный старт: `.env`, выпуск токенов, весь стенд.
up:
    uv run python tools/bootstrap.py up

down:
    docker compose down

# Токен для удалённой машины: `just token worker-nas`.
token name role="worker":
    uv run python tools/bootstrap.py token {{name}} {{role}}

# Аутентификация API: роли, администратор, ротация, отзыв.
auth:
    docker compose exec -T api python - < tests/integration/auth_http.py

# Протокол воркера: регистрация, выдача, продление, завершение.
work:
    uv run python -m tests.integration.work

# Корневой CA Caddy: положить его на удалённую машину и задать WORKER_CA.
ca:
    uv run python tools/bootstrap.py ca

# TLS-периметр: Caddy перед API. Оверлей не трогает остальной стенд.
edge:
    docker compose -f compose.yaml -f compose.edge.yaml up -d --build --wait

# Снять только Caddy: `docker compose down` убрал бы весь стенд.
edge-down:
    docker compose -f compose.yaml -f compose.edge.yaml rm -sf caddy

# Полный сценарий защиты: отказ воркера, отмена, приоритеты, метрики.
demo:
    uv run python -m tests.integration.demo

# Дымовой прогон стека: задача считается, цифры сходятся, убитый воркер не
# теряет задачу.
smoke:
    uv run python -m tests.integration.smoke

# Схема на настоящем Postgres: миграции применяются, ограничения держат,
# повторное применение ничего не ломает. Рецепт для опубликованной базы:
# в конвейере это сервис с портом.
check-migrations:
    uv run python -m tests.integration.migrations

# То же самое на стенде: у базы нет опубликованного порта, поэтому сценарий
# идёт внутрь контейнера API.
check-schema:
    docker compose exec -T api python - < tests/integration/migrations.py

# Токены на настоящей базе: выпуск, ротация, отзыв, в базе только хеш.
# Скрипт идёт внутрь контейнера API: у базы нет опубликованного порта.
check-auth:
    docker compose exec -T api python - < tests/integration/auth_db.py

# То же самое, когда Postgres опубликован: в конвейере это сервис с портом.
check-auth-db:
    uv run python -m tests.integration.auth_db

# Взятие части: занятую часть не берут второй раз, воркер не падает.
check-claim:
    docker compose exec -T api python - < tests/integration/claim.py

# Гонка за имя токена: занятое имя даёт 409, а не 500.
check-token-race:
    docker compose exec -T api python - < tests/integration/token_race.py

# Снимок загрузки по воркерам: резервы, восстановленные из интервалов попыток.
# Перед снимком убираются следы сценария протокола: его воркеры — не часть
# стенда, и в отчёте они только мешают.
capacity:
    docker compose exec -T db psql -v ON_ERROR_STOP=1 -U cluster -d cluster -f - < tests/sql/cleanup.sql
    docker compose exec -T db psql -U cluster -d cluster -f - < tests/sql/capacity.sql

# Порог приоритетов: старая задача без приоритета обгоняет новую с приоритетом.
fairness:
    docker compose exec -T db psql -v ON_ERROR_STOP=1 -U cluster -d cluster -f - < tests/sql/fairness.sql
