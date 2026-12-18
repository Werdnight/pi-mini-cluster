# Мини-кластер вычислительных задач — все команды проекта.
#   just            — список команд
#   just up         — развёртывание всего стека
# Переменные читаются из .env (см. .env.example).

set dotenv-load := true
set positional-arguments := true

worker_replicas := env_var_or_default("WORKER_REPLICAS", "3")
frontend_port := env_var_or_default("FRONTEND_PORT", "8080")
api_port := env_var_or_default("API_PORT", "8000")

## список команд
default:
    @just --list

# ---------------------------------------------------- развёртывание

## собрать и запустить стек: db, migrate, api, N воркеров, frontend
up:
    docker compose up -d --build --scale worker={{worker_replicas}}

## остановить стек, данные в томе сохраняются
down:
    docker compose down

## остановить и удалить тома (данные удаляются!)
destroy:
    docker compose down -v

## состояние сервисов
ps:
    docker compose ps

logs *args: ## листать логи докера (ротация json-file 10m × 3)
    docker compose logs -f --tail=200 {{args}}

# ---------------------------------------------------- база данных

## применить миграции вручную
migrate:
    docker compose run --rm --no-deps api python -m app.migrate

## показать применённые миграции
migrations:
    docker compose exec db psql -U $${POSTGRES_USER:-postgres} -d $${POSTGRES_DB:-cluster_db} -c "SELECT name, applied_at FROM schema_migrations ORDER BY name"

## синтетические данные для EXPLAIN (минимум 100000 записей)
seed count="100000":
    docker compose run --rm --no-deps api python -m app.seed --count {{count}}

# ---------------------------------------------------- кластер

## число воркеров, например: just scale 4
scale n:
    docker compose up -d --scale worker={{n}}

## жёсткий отказ воркера (SIGKILL) — проверка восстановления
kill-worker:
    #!/usr/bin/env bash
    set -euo pipefail
    cid=$(docker compose ps -q worker | head -n1)
    if [ -z "$cid" ]; then echo "нет запущенных воркеров"; exit 1; fi
    echo "SIGKILL воркеру $cid"
    docker kill -s SIGKILL "$cid"

## мягкая остановка воркера (SIGTERM, drain текущих частей)
stop-worker:
    #!/usr/bin/env bash
    set -euo pipefail
    cid=$(docker compose ps -q worker | head -n1)
    if [ -z "$cid" ]; then echo "нет запущенных воркеров"; exit 1; fi
    echo "останавливаем воркер $cid"
    docker stop -t 30 "$cid"

# ---------------------------------------------------- задачи

## поставить демонстрационную очередь из четырёх задач
demo:
    #!/usr/bin/env bash
    set -euo pipefail
    api="http://localhost:{{api_port}}/api/tasks"
    for spec in \
        '{"kind":"monte_carlo.pi","payload":{"points":8000000,"seed":42},"priority":5,"chunk_points":1000000}' \
        '{"kind":"monte_carlo.pi","payload":{"points":4000000,"seed":7},"priority":0}' \
        '{"kind":"monte_carlo.pi","payload":{"points":2000000,"seed":13},"priority":-5}' \
        '{"kind":"arithmetic.sum_squares","payload":{"start":0,"end":6000000,"modulus":1000000007},"priority":2}' ; do
        curl -sS -X POST "$api" -H 'content-type: application/json' -d "$spec"
        echo
    done

## серия однотипных задач для исследования производительности
bench tasks="12":
    curl -sS -X POST "http://localhost:{{api_port}}/api/benchmarks" \
        -H 'content-type: application/json' \
        -d '{"kind":"monte_carlo.pi","tasks":{{tasks}},"payload":{"points":300000,"seed":900},"label":"bench","chunk_points":100000}'
    echo

# ---------------------------------------------------- наблюдение

## обязательные SQL-запросы: состояния, время, ошибки, воркеры
stats:
    curl -sS "http://localhost:{{api_port}}/api/stats/sql"
    echo

## план запроса очереди: до и после индекса
explain:
    curl -sS "http://localhost:{{api_port}}/api/stats/explain"
    echo

## метрики кластера в JSON
metrics:
    curl -sS "http://localhost:{{api_port}}/api/metrics"
    echo

## проверка здоровья API
health:
    curl -sS "http://localhost:{{api_port}}/api/health"
    echo

## краткая сводка для отчёта: здоровье, состояния, метрики, воркеры
report:
    #!/usr/bin/env bash
    set -euo pipefail
    base="http://localhost:{{api_port}}"
    echo "== health =="
    curl -sS "$base/api/health"
    echo
    echo "== состояния =="
    curl -sS "$base/api/stats/statuses"
    echo
    echo "== метрики =="
    curl -sS "$base/api/metrics"
    echo
    echo "== воркеры =="
    curl -sS "$base/api/stats/per-worker"
    echo

# ---------------------------------------------------- резервные копии

## pg_dump в файл
backup out="backup.sql":
    docker compose exec -T db pg_dump -U $${POSTGRES_USER:-postgres} -d $${POSTGRES_DB:-cluster_db} > {{out}}
    echo "сохранено в {{out}}"

# Восстановление: just backup, затем just restore-empty backup.sql (второй postgres на :5433).
## восстановить дамп в пустой экземпляр PostgreSQL
restore-empty file="backup.sql":
    #!/usr/bin/env bash
    set -euo pipefail
    src="{{file}}"
    if [ ! -f "$src" ]; then echo "нет файла $src"; exit 1; fi
    echo "стартуем пустой экземпляр postgres: 127.0.0.1:5433"
    docker run -d --name cluster-restore-check \
        -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=restore -e POSTGRES_DB=cluster_db \
        -p 127.0.0.1:5433:5432 -v cluster-restore-check:/var/lib/postgresql/data \
        postgres:16-alpine >/dev/null
    for i in $(seq 1 30); do
        docker exec cluster-restore-check pg_isready -U postgres -d cluster_db >/dev/null 2>&1 && break
        sleep 1
    done
    docker exec -i cluster-restore-check psql -U postgres -d cluster_db -q < "$src"
    echo "восстановлено из $src"
    echo "проверка: docker exec cluster-restore-check psql -U postgres -d cluster_db -c 'SELECT count(*) FROM tasks'"
    echo "убрать:   docker rm -f cluster-restore-check && docker volume rm cluster-restore-check"

# ---------------------------------------------------- frontend

## перегенерировать API-клиент из openapi.json (orval)
gen:
    cd frontend && npm run gen

## установить зависимости frontend
fe-install:
    cd frontend && npm install

## локальный дев-сервер frontend (проксирует API на :8000)
fe-dev:
    cd frontend && npm run dev