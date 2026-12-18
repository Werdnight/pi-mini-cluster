# Мини-кластер вычислительных задач

Учебный проект на оценку «5». HTTP API на FastAPI принимает задачу, PostgreSQL хранит очередь, несколько контейнеров Python независимо забирают её шаги. Поддерживается несколько доверенных задач: разработчик добавляет модуль в `mini_cluster/tasks/` с четырьмя функциями и регистрирует его; ядро очереди не знает о конкретной задаче. Встроенная задача — расчёт π методом Монте-Карло (`monte_carlo@1`). [Отчёт и результаты](REPORT.md).

## Контракт задачи

Задача — класс в `mini_cluster/tasks/`, зарегистрированный декоратором `@register`:

```python
class Task(Protocol):
    key: str  # 'name@version', ^[a-z][a-z0-9_]{0,47}@[1-9][0-9]{0,8}$

    def validate(self, raw: object) -> dict: ...  # ValueError → HTTP 400
    def split(self, params: dict) -> Iterable[dict]: ...  # 1..10000 payload-объектов
    def compute(self, params: dict, part: PartInput) -> dict: ...
    def finalize(self, params: dict, parts: Sequence[PartResult]) -> dict: ...
```

- `validate` возвращает нормализованные параметры; именно они сохраняются в `jobs.params`.
- `split` вызывается один раз при постановке; payload'ы сохраняются в `parts.payload`, поэтому повторы не зависят от повторного разбиения.
- `compute(params, part)` получает `part = {'ordinal': int, 'payload': dict}`; `finalize(params, parts)` получает список `{'ordinal', 'payload', 'result'}` в порядке `ordinal`.
- `compute`/`finalize` — чистые детерминированные функции; выполняются в дочернем процессе (`spawn`), без соединения с БД, но с унаследованным окружением (это не песочница).
- JSON-граница строгая: только объекты, `allow_nan=False`, без `\u0000` в строках и ключах, глубина ≤ 32, без float в экспоненциальной записи и `-0.0`. Точные дробные значения передавайте строкой или целым.
- Лимиты по умолчанию (`mini_cluster/config.py`, переопределяются env): `MAX_PARTS=10000`, `MAX_PARAMS_BYTES=64 KiB`, `MAX_PAYLOAD_BYTES=64 KiB` на часть, `MAX_TOTAL_PAYLOAD_BYTES=2 MiB`, `MAX_PART_RESULT_BYTES=64 KiB`, `MAX_TOTAL_RESULT_BYTES=2 MiB`, `MAX_FINAL_RESULT_BYTES=1 MiB`, `MAX_FINALIZE_INPUT_BYTES=6 MiB`, `MAX_REQUEST_BYTES=128 KiB`, `MAX_JSON_DEPTH=32`, `WORKER_HEARTBEAT_SECONDS=5`, `WORKER_ALIVE_SECONDS=30`. Инвариант `MAX_FINALIZE_INPUT_BYTES ≥ MAX_TOTAL_PAYLOAD_BYTES + MAX_TOTAL_RESULT_BYTES + MAX_PARAMS_BYTES + MAX_PARTS × FINALIZE_ITEM_OVERHEAD` проверяется при импорте.

Встроенный плагин `monte_carlo@1` (`mini_cluster/tasks/monte_carlo.py`): `points` 1..10¹⁰, `seed` 0..2⁶³−1, `chunk` 1..10⁹ (по умолчанию 10⁶), не более 10 000 частей. Seed части — старшие 63 бита SHA-256 от ASCII `seed:ordinal`; `finalize` возвращает `{"hits": int, "pi": "<12 знаков после точки>"}` (целочисленное half-up округление).

## Запуск с нуля

Нужны Docker с Linux-контейнерами, Docker Compose v2 или новее и Python/uv. Для первого запуска нужен доступ к Docker Hub, GHCR (`ghcr.io` — образ с uv) и PyPI: зависимости зафиксированы в `pyproject.toml` и `uv.lock`, а `Dockerfile` собирает окружение через `uv sync --frozen`. На хосте uv нужен для проверок и сценариев; `.python-version` задаёт Python 3.12. Команды ниже — PowerShell из каталога проекта.

```powershell
# Только при первом запуске: пароль не попадает в Git. Не заменяйте .env у существующей базы.
if (!(Test-Path .env)) { Set-Content -Encoding ascii .env ('POSTGRES_PASSWORD='+[guid]::NewGuid().ToString('N')) }
docker compose up -d --build --wait
docker compose ps
$api='http://127.0.0.1:18763'
$body='{"task":"monte_carlo@1","params":{"points":12000000,"seed":42,"chunk":1000000},"slots":1,"priority":3}'
$id=(Invoke-RestMethod "$api/jobs" -Method Post -ContentType application/json -Body $body).id
Invoke-RestMethod "$api/jobs/$id"
Invoke-RestMethod "$api/jobs/$id/parts?full=1&limit=20"
Invoke-RestMethod "$api/jobs/$id/attempts?limit=500"
Invoke-RestMethod "$api/metrics"
```

Linux/macOS: `test -f .env || (umask 077; echo "POSTGRES_PASSWORD=$(openssl rand -hex 32)" > .env)`; команды `docker compose` те же. Пример: `curl -s -H 'Content-Type: application/json' -d '{"task":"monte_carlo@1","params":{"points":1000000,"seed":42}}' http://127.0.0.1:18763/jobs`. Прочитайте `id`, затем `GET /jobs/<id>` до `state=done`; итог — в поле `result` (`null` до успеха). После успеха `result` имеет вид `{"hits": <int>, "pi": "<десятичная строка>"}`.

## HTTP API

- `POST /jobs` — тело JSON-объект:
  `{"task":"monte_carlo@1","params":{...},"priority":0,"slots":1}`. `task` и `params` обязательны; `priority` 0..9 и `slots` 1..`WORKER_SLOTS` опциональны; неизвестные ключи верхнего уровня → 400. `Content-Length` обязателен (нет → 411; нечисловой/пустой/отрицательный/конфликтующий → 400; больше `MAX_REQUEST_BYTES` → 413). `NaN`/`Infinity`, дубликаты ключей, невалидный JSON/UTF-8 → 400. Неизвестный `task`/версия → 400; ошибки `validate`/`split` (`ValueError`) → 400.
- `GET /jobs/{id}` — строка `jobs`: `id, task, params, priority, slots, state, created, started, ended, result`. `result` — `null` до `done`.
- `GET /jobs/{id}/parts?after=<ordinal>&limit=<n>&full=1` — ответ `{"items": [...], "next_after": <ordinal|null>}`. Строки `parts` включая `finalize` (`kind='finalize'`, `ordinal=N`), сортировка по `ordinal`. `limit` по умолчанию и максимум 1000; с `full=1` — по умолчанию и максимум 20, и добавляются `payload`/`result` (иначе они не возвращаются). `next_after` — `null` на последней странице.
- `GET /jobs/{id}/attempts?after=<id>&limit=<n>` — ответ `{"items": [...], "next_after": <id|null>}`; каждая попытка содержит `kind` (`part`/`finalize`), сортировка по `attempts.id`; `limit` по умолчанию и максимум 500.
- `DELETE /jobs/{id}` — отмена; повторный вызов для терминального состояния возвращает это состояние.
- `GET /health` — проверка БД; `GET /metrics` — метрики, включая `unserved_jobs` (задачи с `queued`-частью, для которых нет живого воркера с подходящим `task` и `capacity ≥ slots`).
- OpenAPI: `GET /docs`, `/openapi.json`. API доступен только на loopback, база — только внутри сети Compose. `.env.example` перечисляет настройки.

## Конвейер CI/CD

Проверки описаны один раз — в `Justfile`, и конвейер только вызывает рецепты: `just style`, `just type`, `just test`, `just check-migrations`, `just smoke` значат одно и то же в терминале и в CI. Версии зависимостей закреплены в `uv.lock` (`ruff 0.17.8`, `ty 1.5.0`), поэтому результат не зависит от машины. `pre-commit` повторяет стиль и типы до пуша.

`.github/workflows/ci.yml` — стадии `check → test → build` и публикация:

| Задача | Стадия | Что делает |
|---|---|---|
| `style` | check | `ruff check` и `ruff format --check` |
| `types` | check | `ty check` на интерпретаторе 3.12 |
| `unit` | test | юнит-тесты: реестр задач, валидация JSON, Монте-Карло |
| `migrations` | test | схема на настоящем Postgres 17: миграции, ограничения, backfill старых задач |
| `stack` | test | живой стек: smoke, расчёт и смерть воркера, fencing внутри контейнера API |
| `build` | build | оба образа собираются тем же Dockerfile, что и `docker compose build` |
| `publish` | publish | образы `api` и `worker` публикуются в GHCR из `main` после проверок |

## Структура проекта

```text
mini_cluster/            пакет приложения
  api.py                 HTTP API на FastAPI
  config.py              лимиты, env-настройки, проверка инварианта лимитов
  validation.py          строгая JSON-валидация, разбор запроса, truncate detail
  db.py                  подключение к PostgreSQL, миграции, помощники SQL
  endpoints.py           пути HTTP API
  scheduler.py           постановка, выдача, завершение попыток, отмена, recovery
  worker.py              цикл воркера, spawn-дети, file-IPC, стриминг finalize
  types.py               типы домена: состояния, строки запросов
  tasks/
    __init__.py          протокол Task, реестр, register/get_task
    monte_carlo.py       плагин monte_carlo@1
  sql/migrations/        DDL-миграции (001, 002, 003 и backfill)
  sql/queries/           SQL-запросы приложения и отчётности
tests/
  test_validation.py     юнит-тесты JSON-границы
  test_tasks.py          юнит-тесты реестра и плагина Монте-Карло
  integration/           сценарии на живом стеке и настоящем PostgreSQL
  sql/                   SQL-сценарии проверок
```

## Схема и SQL

```text
jobs 1 ── N parts 1 ── N attempts N ── 1 workers
```

`jobs` хранит `task`, `params`, `priority`, `slots`, `rank_key`, состояния и единственный итог `result` (JSON-объект); `parts` — порядок, `kind` (`part` или `finalize`), `payload`, состояние, `result`; `attempts` — принадлежность попытки к шагу и воркеру, аренду и исход; `workers` — идентификатор контейнера, ёмкость, набор исполняемых `tasks text[]` и последнее подтверждение `seen`. Ограничения в [001_schema.sql](mini_cluster/sql/migrations/001_schema.sql) и [003_generic_tasks.sql](mini_cluster/sql/migrations/003_generic_tasks.sql): внешние ключи, состояния (`parts` включает `blocked` только для `finalize`), `UNIQUE(job,ordinal)`, `(part,number)`, одна активная попытка части, один `finalize` на задачу, связь `done ↔ result` для `jobs` и `parts`.

Миграции выполняются API в транзакции под advisory lock; список применённых файлов хранит `migrations`. Миграция 003 переносит существующие задачи: старые колонки `points/seed/chunk/hits` сворачиваются в `task='monte_carlo@1'`, `params`, `payload` и `result` (с той же формулой `pi`), для каждой задачи добавляется строка `finalize` (`done`/`cancelled`/`blocked`), старые `attempts` и id сохраняются. Перед обновлением на непустой базе сделайте `pg_dump`; откат — только восстановлением дампа. Запросы для отчётности: [статистика](mini_cluster/sql/queries/statistics.sql), [метрики](mini_cluster/sql/queries/metrics.sql), [выбор задачи](mini_cluster/sql/queries/claim.sql).

## Почему очередь корректна

1. Создание задачи и её частей — одна транзакция: `jobs` и все `parts(kind='part')` плюс одна `parts(kind='finalize', state='blocked')`. Воркер резервирует слоты под блокировкой своей строки `workers`, затем `claim.sql` фильтрует по `task = ANY(workers.tasks)` и делает `FOR UPDATE OF j SKIP LOCKED` по `(rank_key, id)`. Выбор части, создание попытки и смена состояния фиксируются вместе. Вычисление начинается **после COMMIT** в дочернем процессе (`spawn`), который не открывает соединений с БД.
2. Все переходы, меняющие результат или состав активных шагов, сначала блокируют родительскую задачу (`jobs FOR UPDATE`). Для завершения нужны одновременно действующий id попытки, исход `active` и неистёкшая аренда по часам PostgreSQL. Воркер продлевает аренду на 6 секунд, пока дочерний процесс жив; просроченную попытку любой воркер закрывает как `expired`, шаг выдаётся заново. После трёх неудачных попыток шаг и задача завершаются ошибкой, остальные незаконченные шаги отменяются. Повторный расчёт допустим, повторная публикация — нет.
3. `finalize` — такой же шаг очереди: когда последняя обычная часть становится `done`, `finish` под блокировкой родителя переводит `finalize` из `blocked` в `queued`; любой воркер может его взять. Вход `finalize` стримится родителем из БД во временный JSON-файл пачками с продлением аренды и контролем фактических байтов (`MAX_TOTAL_PAYLOAD_BYTES`, `MAX_TOTAL_RESULT_BYTES`, `MAX_FINALIZE_INPUT_BYTES`); ребёнок читает файл, вызывает `finalize(params, parts)` и пишет результат атомарно (`os.replace`). Успех `finalize` пишет `parts.result` и `jobs.result` в одной транзакции; `finish` проверяет, что задача ещё `running`.
4. Сортировка по `epoch(now) − 10 × priority`, затем `id`. Старейшая задача с приоритетом 0 обгоняет любую задачу приоритета 9, поступившую более чем на 90 секунд позже. Слоты — резерв ёмкости: шаг занимает один процесс и резервирует `job.slots` (включая `finalize`); контейнер ограничивается отдельно через cgroups.
5. Отмена берёт ту же блокировку родителя: либо фиксируется окончательный успех, либо больше никто не опубликует результат. `terminate` отменяет `blocked/queued/running`-шаги и активные попытки; уже `done`-части остаются для аудита. Частичный итог наружу не выдаётся (`result` остаётся `null`). `recover` находит просроченную активную попытку без блокировок и закрывает её через `finish` (блокировки `jobs → attempts`), поэтому параллельные `recover`/`finish`/`cancel` не дают deadlock.
6. Значения проходят через `jsonb`: float в экспоненциальной записи и `-0.0` отвергаются, точные дробные величины передаются строкой/целым. Нарушение лимитов на submit — 400; на compute/finalize — попытка `failed` с обрезанным detail (детерминированные ошибки тратят все 3 попытки).

## Проверки и защита

На отдельном учебном стенде, без параллельной отправки задач:

```powershell
uv sync --locked
just style
just type
just test                   # юнит-тесты валидации, реестра задач и Монте-Карло
uv run python -m tests.integration.demo        # убивает контейнер, возвращает воркеры
uv run python -m tests.integration.smoke       # короткая версия: задача считается, воркер не теряет задачу
Get-Content tests/integration/fencing.py -Raw | docker compose exec -T api python -
Get-Content -Raw tests/integration/migrations.py | docker compose exec -T api python -
Get-Content tests/integration/fairness.sql -Raw | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U cluster -d cluster
uv run python -m tests.integration.benchmark   # меняет число и CPU воркеров; возвращает три
uv run python -m tests.integration.database    # восстановление и планы в отдельном временном PostgreSQL
uv run python -m tests.integration.persistence # пересоздаёт контейнеры, сравнивает задачу из demo.py
uv run python -m tests.integration.results     # формирует числовой раздел отчёта
```

`just` — GNU-совместимый исполнитель рецептов; на Windows ему нужен `sh` из Git Bash. Рецепты описаны в `Justfile`, те же команды повторяет конвейер.

`tests/integration/database.py` запускает чистый экземпляр без опубликованного порта, проверяет отсутствие `jobs`, передаёт бинарный `pg_dump -Fc` в `pg_restore -e` через временный файл, сравнивает счётчики и контрольные суммы записей и проверяет план `claim.sql` при `task = ANY(...)`. Для постоянной копии: `docker compose exec -T db pg_dump -Fc -U cluster -f /tmp/cluster.dump cluster`, затем `docker compose cp db:/tmp/cluster.dump ./cluster.dump`.

Проверка сохранности тома: дождитесь `done`, запишите `id` и `result`, выполните `docker compose down`, затем `docker compose up -d --wait` и повторите `GET /jobs/<id>`. `down` сохраняет `pgdata`; `down -v` удаляет данные. Полная остановка стенда — `docker compose down`.

Для защиты: показать задачу и её части (включая `finalize`), историю `expired → done`, метрики (`unserved_jobs`), планы и восстановленную контрольную сумму. Полезно поменять `WORKER_CPUS` и проверить `docker inspect`, либо объяснить, что произойдёт при исключении проверки `expires` в `mini_cluster.scheduler.finish`. Ограничения: дочерний процесс наследует окружение воркера и не является песочницей; `split` выполняется в API и не ограничен по времени; `compute`/`finalize` должны быть детерминированными.
