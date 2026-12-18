# Мини-кластер вычислительных задач

Учебный проект на оценку «5». HTTP API на FastAPI принимает задачу Монте-Карло, PostgreSQL хранит очередь, несколько контейнеров Python независимо забирают её части. [Отчёт и результаты](REPORT.md).

## Запуск с нуля

Нужны Docker с Linux-контейнерами, Docker Compose v2 или новее и uv. Для первого запуска нужен доступ к Docker Hub, GHCR (`ghcr.io` — образ с uv) и PyPI: зависимости зафиксированы в `pyproject.toml` и `uv.lock`, а `Dockerfile` собирает окружение через `uv sync --frozen`. На хосте uv нужен для проверок и сценариев; `.python-version` задаёт Python 3.12. Команды ниже — PowerShell из каталога проекта.

```powershell
# Только при первом запуске: пароль не попадает в Git. Не заменяйте .env у существующей базы.
if (!(Test-Path .env)) { Set-Content -Encoding ascii .env ('POSTGRES_PASSWORD='+[guid]::NewGuid().ToString('N')) }
docker compose up -d --build --wait
docker compose ps
$api='http://127.0.0.1:18763'
$id=(Invoke-RestMethod "$api/jobs" -Method Post -ContentType application/json -Body '{"points":12000000,"seed":42,"chunk":1000000,"slots":1,"priority":3}').id
Invoke-RestMethod "$api/jobs/$id"
Invoke-RestMethod "$api/jobs/$id/parts"
Invoke-RestMethod "$api/jobs/$id/attempts"
Invoke-RestMethod "$api/metrics"
```

Linux/macOS: `test -f .env || (umask 077; echo "POSTGRES_PASSWORD=$(openssl rand -hex 32)" > .env)`; команды `docker compose` те же. Пример отправки: `curl -s -H 'Content-Type: application/json' -d '{"points":1000000,"seed":42}' http://127.0.0.1:18763/jobs`. Прочитайте `id`, затем `GET /jobs/<id>` до `done`. Число π и средние метрики точного SQL-типа `numeric` выдаются десятичными строками; `hits` — целое. До успеха `pi` равен `null`.

`points` (1…10¹⁰) и `seed` (0…2⁶³−1) обязательны. Необязательные целые: `chunk` (размер части 1…10⁹, по умолчанию 10⁶, максимум 10 000 частей), `priority` (0…9, по умолчанию 0), `slots` (1…`WORKER_SLOTS`, по умолчанию 1). Для ошибки параметров возвращается HTTP 400; для отсутствующей задачи — 404. `DELETE /jobs/<id>` отменяет задачу; повторный вызов для терминального состояния возвращает это состояние. API доступен только на loopback, база — только внутри сети Compose. Интерактивная документация OpenAPI — `GET /docs` (схема — `/openapi.json`) на том же loopback-порту. `.env.example` перечисляет настройки. При смене `API_PORT` поменяйте адрес и задайте `$env:API_PORT` перед испытаниями.

## Конвейер CI/CD

Проверки описаны один раз — в `Justfile`, и конвейер только вызывает рецепты: `just style`, `just type`, `just test`, `just check-migrations`, `just smoke` значат одно и то же в терминале и в CI. Версии зависимостей приложения (`fastapi`, `uvicorn`, `psycopg`) и инструментов закреплены в `uv.lock` (`ruff 0.17.8`, `ty 1.5.0`), поэтому результат не зависит от того, что стоит на машине. `pre-commit` повторяет стиль и типы до пуша.

`.github/workflows/ci.yml` — конвейер, стадии `check → test → build` и публикация:

| Задача | Стадия | Что делает |
|---|---|---|
| `style` | check | `ruff check` и `ruff format --check` |
| `types` | check | `ty check` на интерпретаторе 3.12 — том же, что в образе |
| `unit` | test | юнит-тесты: разбиение на части и проверка входных данных |
| `migrations` | test | схема на настоящем Postgres 17: миграции применяются один раз, ограничения, внешние ключи и частичные индексы держат |
| `stack` | test | живой стек: задача считается, сумма частей сходится с независимым пересчётом по seed, убитый воркер задачу не теряет; сверх того — проверка fencing внутри контейнера API |
| `build` | build | оба образа собираются тем же Dockerfile, что и `docker compose build`, и никуда не публикуются: сломанный Dockerfile должен ломать проверку, а не следующее развёртывание |
| `publish` | publish | образы `api` и `worker` публикуются в GHCR (`ghcr.io/werdnight/pi-mini-cluster/…`) из ветки `main` и только после всех проверок |

Локально то же самое:

```powershell
uv sync --locked
just style
just type
just test
```

## Структура проекта

```text
mini_cluster/            пакет приложения
  api.py                 HTTP API на FastAPI
  db.py                  подключение к PostgreSQL, миграции, помощники SQL
  endpoints.py           пути HTTP API для маршрутов и клиентских сценариев
  model.py               проверка входа, разбиение задачи, расчёт Монте-Карло
  scheduler.py           постановка, выдача и завершение попыток, отмена
  worker.py              цикл воркера и дочерние процессы
  types.py               типы домена: состояния, параметры, строки запросов
  sql/migrations/        DDL-миграции схемы
  sql/queries/           SQL-запросы приложения и отчётности
tests/
  test_model.py          юнит-тесты без базы
  integration/           сценарии на живом стеке и настоящем PostgreSQL
  sql/                   SQL-сценарии проверок
```

## Схема и SQL

```text
jobs 1 ── N parts 1 ── N attempts N ── 1 workers
```

`jobs` хранит пользовательский ввод, временные отметки и единственный итог; `parts` — порядок, фактическое число точек, производный seed и число попаданий; `attempts` — неизменяемую принадлежность попытки к части и воркеру, срок аренды и исход; `workers` — идентификатор контейнера, ёмкость и последнее подтверждение работоспособности. Ограничения в [DDL](mini_cluster/sql/migrations/001_schema.sql): внешние ключи, допустимые состояния и диапазоны, уникальные `(job,ordinal)`, `(part,number)`, максимум одна активная попытка части. Миграции выполняются API в транзакции под advisory lock; список применённых файлов хранит `migrations`. Запросы для отчётности: [статистика](mini_cluster/sql/queries/statistics.sql), [метрики](mini_cluster/sql/queries/metrics.sql), [выбор задачи](mini_cluster/sql/queries/claim.sql).

```powershell
Get-Content mini_cluster/sql/queries/statistics.sql -Raw | docker compose exec -T db psql -U cluster -d cluster
Get-Content tests/sql/capacity.sql -Raw | docker compose exec -T db psql -U cluster -d cluster
docker compose logs worker
docker stats --no-stream
```

## Почему очередь корректна

1. Создание задачи и всех её частей — одна транзакция. Воркер резервирует слоты под блокировкой своей строки, затем выполняет `FOR UPDATE OF j SKIP LOCKED`: другой диспетчер пропустит занятую строку родителя. Выбор части, создание попытки и смена состояния фиксируются вместе. Вычисление начинается **после COMMIT** в дочернем процессе, который не открывает соединений с БД. Несколько воркеров могут рассчитывать разные части одной задачи.
2. Все операции, меняющие результат или состав активных частей, сначала блокируют родительскую задачу. Для завершения нужны одновременно действующий номер записи попытки, исход `active` и неистёкшая аренда по часам PostgreSQL. Воркер продлевает аренду на 6 секунд, пока дочерний процесс жив. Просроченную попытку любой диспетчер закрывает как `expired`; задание части выдаётся заново. После трёх неудачных попыток часть и родитель завершаются ошибкой, остальные незаконченные части отменяются. Повторный запуск расчёта допустим, повторная публикация — нет.
3. Последняя часть публикует `SUM(hits)` только при `bool_and(state='done')`. Формула — `4 × Σhits / Σpoints`, а не среднее оценок частей. Деление на части фиксировано; seed части — старшие 63 бита SHA-256 от ASCII `seed:ordinal`. При том же разбиении и реализации число воркеров и повторы не меняют результат. Изменение `chunk` меняет последовательности точек.
4. Сортировка по `время_поступления_в_секундах − 10 × priority`, затем `id`. Старейшая задача с приоритетом 0 обгоняет любую задачу приоритета 9, поступившую более чем на 90 секунд позже. Гарантия предполагает доступность воркера нужной ёмкости и конечность ранее поставленной работы. Слоты — **резерв ёмкости**, а не обещание распараллелить один расчёт: часть занимает один процесс и резервирует запрошенное число слотов; контейнер ограничивается отдельно через cgroups.
5. Отмена приобретает ту же блокировку родителя: либо успел зафиксироваться окончательный успех, либо больше никто не опубликует результат. Уже посчитанные части остаются для аудита; ожидающие и выполняющиеся отменяются. Диспетчер останавливает дочерний процесс при следующей проверке аренды. Частичный итог наружу не выдаётся.

## Проверки и защита

На отдельном учебном стенде, без параллельной отправки задач:

```powershell
uv sync --locked
just test                   # юнит-тесты: разбиение на части и проверка входных данных
uv run python -m tests.integration.demo        # действительно убивает один из контейнеров; в конце возвращает воркеры
uv run python -m tests.integration.smoke       # короткая версия: задача считается, убитый воркер задачу не теряет
Get-Content tests/integration/fencing.py -Raw | docker compose exec -T api python -
Get-Content tests/sql/fairness.sql -Raw | docker compose exec -T db psql -v ON_ERROR_STOP=1 -U cluster -d cluster
uv run python -m tests.integration.benchmark   # меняет количество и CPU воркеров; в конце возвращает три
uv run python -m tests.integration.database    # проверяет восстановление и планы в отдельном временном PostgreSQL
uv run python -m tests.integration.persistence # пересоздаёт контейнеры, сравнивает результат задачи из demo.py
uv run python -m tests.integration.results     # формирует числовой раздел отчёта из сохранённых измерений
```

`just` — GNU-совместимый исполнитель рецептов; на Windows ему нужен `sh` из Git Bash, без него вызов выглядит как `just --shell cmd --shell-arg /c test`, и локальные хуки `pre-commit` тоже не запустятся. Рецепты описаны в `Justfile`, те же команды повторяет конвейер.

`tests/integration/database.py` запускает чистый экземпляр без опубликованного порта, проверяет отсутствие `jobs`, передаёт бинарный `pg_dump -Fc` в `pg_restore -e` через временный файл, сравнивает счётчики и контрольные суммы записей. Синтетические данные создаются только в восстановленном экземпляре, внутри откатываемой транзакции. Для постоянной копии воспользуйтесь `docker compose exec -T db pg_dump -Fc -U cluster -f /tmp/cluster.dump cluster`, затем `docker compose cp db:/tmp/cluster.dump ./cluster.dump`. Бинарный дамп не пропускайте через текстовый конвейер PowerShell.

Проверка сохранности тома: дождитесь `done`, запишите `id` и `hits`, выполните `docker compose down`, затем `docker compose up -d --wait` и повторите `GET /jobs/<id>`. `down` сохраняет `pgdata`; `down -v` удаляет данные. Полная остановка стенда — `docker compose down`.

Для защиты: показать одну задачу и её части; затем историю с `expired → done`, график, планы и восстановленную контрольную сумму. Для индивидуального изменения удобно поменять лимит `WORKER_CPUS` и проверить `docker inspect`, либо объяснить, что произойдёт при исключении проверки `expires` в `mini_cluster.scheduler.finish`.
