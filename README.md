# Мини-кластер вычислительных задач

Учебная модель вычислительного кластера: приём задач, очередь в PostgreSQL,
распределённое выполнение частей на нескольких воркерах, приоритеты, отмена,
восстановление после отказа, метрики и планы запросов.

**Заявленный уровень: 5** (включает уровни 3 и 4).

| Слой | Технологии |
| --- | --- |
| API и воркеры | Python 3.12, FastAPI, pydantic + pydantic-settings, asyncpg, logging |
| База данных | PostgreSQL 16, SQL-миграции, очередь без брокера (SKIP LOCKED) |
| Frontend | React 18 + TypeScript, Vite, @tanstack/react-query, клиент сгенерирован **orval** |
| Раздача | **Caddyfile** (статика + reverse_proxy `/api`), ротация access-лога |
| Оркестрация | Docker Compose (якоря без дублирования), Dockerfile в `backend/` и `frontend/` |
| Команды | **Justfile** |

---

## 1. Быстрый старт

```bash
cp .env.example .env     # задайте POSTGRES_PASSWORD и параметры кластера
just up                  # db -> migrate -> api -> worker × WORKER_REPLICAS -> frontend
just demo                # очередь из четырёх демонстрационных задач
just report              # состояния, метрики, воркеры
```

* API: <http://localhost:8000> (OpenAPI: `/api/docs`)
* Интерфейс: <http://localhost:8080>
* PostgreSQL на хосте: `127.0.0.1:5432` (только локально)

Полезные команды: `just ps`, `just logs`, `just scale 4`, `just kill-worker`,
`just stop-worker`, `just seed 100000`, `just explain`, `just bench`, `just backup`,
`just down` (данные в томе сохраняются), `just destroy` (тома удаляются).

---

## 2. Структура репозитория

```
backend/
  Dockerfile               # один образ: API, миграции, воркеры
  pyproject.toml, uv.lock  # зависимости backend (uv): fastapi, uvicorn, pydantic, asyncpg
  Justfile                 # команды backend: style, type, test, smoke, миграции
  migrations/001_init.sql  # таблицы, FK, CHECK, уникальные ограничения
  migrations/002_indexes.sql
  tests/                   # юнит-тесты обработчиков и дымовой прогон стека
  app/
    api/                   # FastAPI: app.py, routes.py, metrics.py
    core/                  # settings.py (pydantic-settings), logging.py (ротация логов)
    db/                    # pool.py (asyncpg), repository.py (весь SQL кластера)
    tasks/                 # protocol.py (TaskHandler + реестр), worker.py, handlers/
    cli/                   # migrate.py (SQL-миграции), seed.py (100 000 записей)
    utils.py               # общие вспомогательные функции
frontend/
  Dockerfile               # node build -> Caddy
  Caddyfile                # статика, reverse_proxy /api, ротация лога
  Justfile                 # команды frontend: gen, install, dev, build, typecheck
  orval.config.ts          # генерация API-клиента из openapi.json
  src/api/generated.ts     # сгенерировано орвалом (не редактировать вручную)
docker-compose.yml         # якоря x-* : окружение, логи, рестарт, сборка
Justfile                   # общие команды стека (Docker Compose)
.env.example               # пример конфигурации без секретов
.github/workflows/ci.yml   # CI: проверки, сборка образов, публикация в GHCR
```

---

## 3. Модель данных

* **workers** — воркеры: `cpu_slots`, `concurrency`, `last_heartbeat`, `status`.
* **tasks** — задачи: `kind`, `payload` (JSONB), `priority`, `cpu_slots`,
  `part_count`, `chunk_points`, `split_seed` (параметры разбиения),
  `status` (`queued → running → completed | failed | canceled`, плюс `cancelling`),
  `result`, `error`, времена.
* **task_parts** — детерминированные части: `idx`, `seed`, `points`, `params` (JSONB),
  `metric`/`weight`, `status`, `worker_id`, `attempt_id`, `retries`,
  `UNIQUE (task_id, idx)`.
* **attempts** — история попыток: `attempt_no`, `state`
  (`running/succeeded/failed/lost/stale/canceled`), `duration_ms`, `error`.
* **results** — единственный итог задачи: **PK по `task_id`**.
* **schema_migrations** — применённые миграции.

Ограничения: `CHECK (points > 0)`, `CHECK (priority BETWEEN -10 AND 10)`,
`CHECK (cpu_slots > 0)`, внешние ключи с `ON DELETE CASCADE/SET NULL`.

---

## 4. Как это работает

### Захват части (границы транзакции)

```sql
WITH used AS (
    SELECT COALESCE(SUM(p2.cpu_slots), 0)::int AS slots
      FROM task_parts p2 WHERE p2.worker_id = $1 AND p2.status = 'running'
)
UPDATE task_parts p
   SET status = 'running', worker_id = $1, attempt_id = $2, started_at = now()
  FROM used u
 WHERE p.id = (
         SELECT cand.id
           FROM task_parts cand
           JOIN tasks t ON t.id = cand.task_id
          WHERE cand.status = 'queued'
            AND t.status IN ('queued', 'running')
            AND t.cancel_requested_at IS NULL
            AND u.slots + cand.cpu_slots <= $3          -- ёмкость воркера
          ORDER BY (t.priority + LEAST(50, FLOOR(EXTRACT(EPOCH FROM (now() - t.created_at)) / $4))::int) DESC,
                   t.created_at, cand.idx               -- приоритет + старение
          FOR UPDATE OF cand SKIP LOCKED                -- не блокируем других воркеров
          LIMIT 1)
RETURNING p.*;
```

* Транзакция закрывается сразу после захвата — **блокировка строки не
  удерживается во время вычисления**.
* История попытки (`INSERT INTO attempts`) создаётся в той же транзакции.
* Фиксация результата — отдельная короткая транзакция с условием
  `WHERE id = $part AND attempt_id = $attempt AND status = 'running'`:
  устаревшая попытка не пишет данные и получает исход `stale`.
* Итог собирается под блокировкой строки задачи; запись в `results` —
  `INSERT … ON CONFLICT (task_id) DO NOTHING`, поэтому второго итога не бывает.

### Восстановление после отказа

Воркер шлёт heartbeat каждые `WORKER_HEARTBEAT_INTERVAL_S`. Reaper в API-процессе
каждые `REAPER_INTERVAL_S` находит попытки, чей воркер молчит дольше
`WORKER_HEARTBEAT_TIMEOUT_S`, помечает их `lost`, а части возвращает в очередь
(или в `failed`, если исчерпан `MAX_ATTEMPTS`).

### Приоритеты без голода

Эффективный приоритет = `priority + LEAST(50, elapsed / PRIORITY_AGING_SECONDS)`:
задача с приоритетом −10 стартует раньше, чем через полчаса ожидания.

### Отмена

`POST /api/tasks/{id}/cancel`: ожидающие части → `canceled`, выполняющиеся
дорабатывают, частичный результат остаётся в `task_parts` и в ответе API, но в
`results` не пишется. Порядок блокировок «части → задача» совпадает с захватом и
фиксацией, поэтому взаимоблокировок нет.

### Протокол задачи (уровень 5)

`backend/app/tasks/protocol.py` описывает интерфейс `TaskHandler`:

* `plan(params, chunk_points)` — детерминированное разбиение и seed'ы частей;
* `run_part(part)` — чистое вычисление одной части;
* `combine(parts)` — свёртка частей в итог.

Новый вид задачи = один класс + `@register`; диспетчер менять не нужно.

---

## 5. SQL-запросы (уровень 3)

Готовые запросы отдаёт `GET /api/stats/sql` (и лежат в `backend/app/db/repository.py`):

1. число задач по состояниям;
2. среднее время выполнения;
3. доля ошибок;
4. число выполненных задач по воркерам;
5. история попыток и их исходы;
6. ожидание в очереди (avg / p50 / max);
7. повторные попытки по частям;
8. занятость CPU-слотов воркеров.

План выбора следующей части — `GET /api/stats/explain` (до и после индекса;
эквивалент миграции 001 против 001 + 002).

---

## 6. Проверочные сценарии

1. **Чистое окружение.** `cp .env.example .env && just up` → `just demo` →
   результаты видны в интерфейсе → `just down && just up` → данные на месте.
2. **Конкуренция.** `just scale 4`, поставить длинную задачу, убедиться в
   `/api/stats/per-worker`, что части распределены и ни одна часть не закреплена
   за двумя активными попытками.
3. **Отказ.** `just kill-worker` во время расчёта → в логах `part requeued` /
   в истории попытка `lost`, задача завершается корректно.
4. **Отмена и приоритеты.** Отменить задачу с кнопки, поставить задачи с
   приоритетами −10 и +10 и запросами CPU-слотов — убедиться, что ёмкость
   воркера не превышается, а низкоприоритетная задача стартует.
5. **Объёмы и планы.** `just seed 100000 && just explain`.
6. **Резервные копии.** `just backup`, затем восстановление в пустой экземпляр
   PostgreSQL (см. `just restore`).

---

## 7. Исследовательская часть

* Зафиксировать конфигурацию: `WORKER_REPLICAS`, `WORKER_CPUS`, `WORKER_CPU_SLOTS`,
  `WORKER_CONCURRENCY`, `DEFAULT_CHUNK_POINTS`, число точек.
* `just bench 12` — серия однотипных задач; повторить при 1, 2 и 4 воркерах с
  одним и тем же суммарным лимитом CPU (`WORKER_CPUS` × число воркеров = const).
* Сравнить в `/benchmarks`: ожидание, время выполнения, wall-время серии,
  задач в секунду; подкрепить графиками из интерфейса.
* Допустимое отсутствие ускорения объяснить: ограничение CPU контейнера,
  накладные расходы на транзакции PostgreSQL, слишком мелкие части,
  конкуренция за базу — вывод должен опираться на измерения.

---

## 8. Журнал использования ИИ (кратко)

| # | Задача | Решение | Проверка | Исправления |
| --- | --- | --- | --- | --- |
| 1 | Универсальный протокол для параллелизации любой задачи | Интерфейс `TaskHandler` из четырёх чистых функций + реестр | Два обработчика, идентичный результат при одном seed в двух запусках | В реестр попадал класс, а не экземпляр — `register()` теперь инстанцирует класс |
| 2 | Атомарный захват без долгих блокировок | `FOR UPDATE SKIP LOCKED` + проверка ёмкости слотов в одном запросе | Два воркера, EXPLAIN плана до/после индекса | `cancel_task` блокировал задачу раньше частей (deadlock) — порядок приведён к «части → задача»; строка интервала заменена на `timedelta` |
| 3 | Поведение при отказе воркера | Heartbeat + reaper, лимит попыток, история попыток | SIGKILL во время расчёта: часть ушла другому воркеру, итог собран | Ничего не принято на веру: воспроизведено на локальной PostgreSQL до контейнеров |
| 4 | API-клиент для frontend и ротация логов | orval по `openapi.json`; `RotatingFileHandler` + json-file + roll_size в Caddy | `npm run gen`, `npm run typecheck`, сборка | Хуки возвращали `AxiosResponse` — добавлен интерцептор axios; fallback каталога логов при отсутствии прав |

---

## 9. Переменные окружения

Смотрите `.env.example`: `WORKER_REPLICAS`, `WORKER_CPU_SLOTS`,
`WORKER_CONCURRENCY`, `WORKER_HEARTBEAT_*`, `REAPER_INTERVAL_S`, `MAX_ATTEMPTS`,
`DEFAULT_CHUNK_POINTS`, `PRIORITY_AGING_SECONDS`, `API_CPUS`, `WORKER_CPUS`,
`API_MEM_LIMIT`, `WORKER_MEM_LIMIT`, `LOG_LEVEL`, `LOG_DIR`, `LOG_MAX_BYTES`,
`LOG_BACKUP_COUNT`, `POSTGRES_*`, `CLUSTER_DATABASE_URL`, порты.

Действующие секреты в исходный код не включены: команда `docker compose up`
без `.env` завершится подсказкой задать `POSTGRES_PASSWORD`.
