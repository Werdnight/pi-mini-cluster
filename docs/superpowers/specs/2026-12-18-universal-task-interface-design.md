# Универсальный интерфейс задач для мини-кластера

Дата: 2026-12-18
Статус: спецификация v3, ревью внесено, ожидает утверждения пользователя

## 1. Задача и цель

Сейчас мини-кластер зашит под одну задачу — расчёт π методом Монте-Карло: `jobs`/`parts` хранят `points/seed/chunk/hits`, `scheduler.finish` делает SQL `sum(hits)`, `worker` вызывает `count_hits`, а API вычисляет `pi` в `SELECT`.

Цель: сделать ядро очереди универсальным для доверенных задач из репозитория. Разработчик новой задачи пишет только модуль с несколькими функциями и регистрирует его; ядро (`scheduler`, `worker`, `api`, SQL очереди) не знает про конкретную задачу. Инварианты очереди — аренда, fencing, повторы, отмена, приоритеты, слоты, восстановление — сохраняются.

## 2. Область

Входит:
- контракт плагина задачи и статический реестр;
- миграция схемы 003 и перенос существующих данных;
- обобщённые `submit`/`claim`/`finish`/`terminate`/`recover`;
- фаза `finalize` как шаг той же очереди;
- перенос Монте-Карло в плагин `monte_carlo@1`;
- обобщённый HTTP API и обновление отчётных SQL-запросов;
- метрика задач без подходящего воркера;
- исправление найденных Hephaestus дефектов: `blocked` в `terminate`, `finish` без `bool_and`, capability-фильтр, deadlock на pipe, обработка ошибок, пустой `split`, ограничения и миграция.

Не входит (отложено):
- загрузка чужого кода, образы на задачу, песочница и изоляция окружения (дочерний процесс наследует env родителя);
- зависимости частей (DAG), итеративные задачи;
- ассоциативный `combine` и стриминг больших результатов;
- таймауты/хуки отмены пользовательского кода (в том числе ограничение времени `split` в API);
- отдельные слоты для `finalize` и ограничение числа одновременных `finalize` на воркере;
- досрочный отказ без ретраев для детерминированных ошибок;
- zero-downtime rolling upgrade разных версий задач.

## 3. Ключевые решения

1. **Результат `finalize` хранится и в `parts.result`, и в `jobs.result`.** Это сохраняет единый `CHECK ((state='done') = (result IS NOT NULL))` для обеих таблиц, даёт аудит шага и не требует особой ветки в ограничениях. Запись происходит в одной транзакции `finish`.
2. **Лимит 10 000 обычных частей не включает `finalize`.** `split` обязан вернуть от 1 до 10 000 payload'ов; пустой `split` — `ValueError` → HTTP 400. Строка `finalize` создаётся фреймворком и в лимит не входит (итого до 10 001 строки `parts` на задачу).
3. **Миграция 003 переносит старые данные, а не требует чистого тома.** Старые задачи backfill'ятся в `monte_carlo@1`; для каждой добавляется `finalize`-строка; старые колонки удаляются только после backfill.
4. **Слоты `finalize` равны `jobs.slots`.** `claim` резервирует слоты одинаково для обоих видов шагов; `capacity.sql` и семантика слотов не меняются. Это явно фиксируется в README.
5. **IPC родитель ↔ ребёнок через файлы во временном каталоге**, процессы запускаются через контекст `spawn`. Это устраняет deadlock на `mp.Pipe` при результатах больше буфера pipe, не даёт ребёнку унаследовать соединение с БД и позволяет родителю не держать вход `finalize` в памяти.
6. **JSON-граница строгая:** только объекты (`dict`), канонический JSON, `allow_nan=False`, без `\u0000` в строках и ключах, ограниченная глубина, без float в экспоненциальной записи и без `-0.0` (`jsonb` нормализует такие числа: `1e16` возвращается как `int`, размер записи меняется, отрицательный ноль теряется). Невалидные/слишком большие данные отвергаются до записи в БД или помечают попытку `failed` с диагностикой.
7. **`finalize` получает `ordinal` и `payload` вместе с `result`.** Задачи, у которых итог зависит от входных весов/размеров части, выразимы без хаков.
8. **`combine` не вводится сейчас.** Вход `finalize` (payload + result всех частей) ограничен суммами 2 MiB + 2 MiB; файл входа целиком — 6 MiB (раздел 9, лимит выводится формулой). Родитель не строит список в памяти, а стримит данные из БД в файл короткими пачками; весь список живёт только в дочернем процессе. Размер контролируется по фактически записанным байтам, а не SQL-оценкой. Достаточность лимитов при `mem_limit: 192m` и полной загрузке слотов подтверждается калибровочным тестом (раздел 12, п. 9), а не расчётом: коэффициент раздувания Python-объектов относительно JSON принят как оценка 6–10× и должен быть измерен.
9. **Задачи остаются доверенными и статическими.** Реестр импортируется в API и воркере из одного образа; `workers.tasks` обновляется при старте воркера. Задача без подходящего воркера остаётся в `queued` и видна в метрике `unserved_jobs`.

## 4. Контракт задачи

Модуль в `mini_cluster/tasks/`, класс, зарегистрированный декоратором `@register`:

```python
from collections.abc import Iterable, Sequence
from typing import Any, Protocol, TypedDict

class PartInput(TypedDict):
    ordinal: int
    payload: dict[str, Any]

class PartResult(TypedDict):
    ordinal: int
    payload: dict[str, Any]
    result: dict[str, Any]

class Task(Protocol):
    key: str  # 'name@version', fullmatch ^[a-z][a-z0-9_]{0,47}@[1-9][0-9]{0,8}$
    def validate(self, raw: object) -> dict[str, Any]: ...
    def split(self, params: dict[str, Any]) -> Iterable[dict[str, Any]]: ...
    def compute(self, params: dict[str, Any], part: PartInput) -> dict[str, Any]: ...
    def finalize(self, params: dict[str, Any], parts: Sequence[PartResult]) -> dict[str, Any]: ...
```

Реестр (`mini_cluster/tasks/__init__.py`): `TASKS: dict[str, Task]` (экземпляры). `register(cls)` создаёт экземпляр без аргументов, проверяет формат и уникальность `key` и наличие четырёх методов, кладёт экземпляр в `TASKS` и возвращает класс. Версия без ведущих нулей и `@0` (`name@01` отвергается). Дубликат `key` — ошибка при импорте. Импорт модулей задач в `__init__` явный. Реестр не зависит от БД. Типы `PartInput`/`PartResult` определены только здесь и не дублируются в `types.py`.

Правила для реализации задачи:
- `validate`: вход — разобранный JSON-объект; возвращает **нормализованный** `dict` параметров (с подставленными значениями по умолчанию) или кидает `ValueError` (API → 400). Прочие исключения — баг плагина (HTTP 500/лог). В БД сохраняются нормализованные параметры.
- `split`: детерминированный генератор/список JSON-объектов payload. Фреймворк итерирует его сам, останавливаясь после `MAX_PARTS + 1` элемента (защита от бесконечного генератора), и отвергает пустой результат или превышение `MAX_PARTS`.
- `compute(params, part)`: чистая детерминированная функция (повтор при ретрае должен давать тот же результат); возвращает JSON-объект.
- `finalize(params, parts)`: чистая детерминированная функция; получает части в порядке возрастания `ordinal`, каждая — `{ordinal, payload, result}`; возвращает JSON-объект.
- Значения в `params`/`payload`/`result` проходят через `jsonb`: дробные величины, для которых важна точная запись, плагин должен передавать строкой или целым (как `pi` в Монте-Карло); float в экспоненциальной записи и `-0.0` отвергаются границей (решение 6).
- Задачи не обращаются к БД и сети; вычисления идут в дочернем процессе без соединения с БД (но с унаследованным окружением — это не песочница).
- Ключ `name@version` меняется при изменении поведения; воркер исполняет только те ключи, которые есть в его образе и рекламируются в `workers.tasks`.

Плагин `monte_carlo@1` (`mini_cluster/tasks/monte_carlo.py`) переносит текущую логику:
- `validate`: `points` 1..10¹⁰, `seed` 0..2⁶³−1, `chunk` 1..10⁹ (по умолчанию 10⁶). Значения — только целые JSON-числа: `bool` и float отвергаются. Число частей `ceil(points / chunk)` не более 10 000.
- `split`: тот же `partition` — `min(chunk, points - start)` и seed части `int.from_bytes(sha256(f"{seed}:{ordinal}")[:8], "big") >> 1`.
- `compute`: `{"hits": count_hits(payload["points"], payload["seed"])}`.
- `finalize`: `total = sum(hits)`; результат `{"hits": total, "pi": <строка>}`. `pi` считается только целочисленной арифметикой, без `Decimal` и его контекста: `scaled = (8 * total * 10**12 + points) // (2 * points)` (округление half-up), `pi = f"{scaled // 10**12}.{scaled % 10**12:012d}"`. Формат — десятичная строка ровно с 12 знаками. Миграция (раздел 5.1) использует ту же формулу.

Старый `mini_cluster/model.py` расщепляется: Монте-Карло уходит в плагин, общие проверки JSON/лимитов (размер, глубина, NUL, `allow_nan`, float-правила) и валидация полей `priority`/`slots` (целые, не `bool`) — в `mini_cluster/validation.py`.

## 5. Схема и миграция 003

Миграция выполняется **в одной транзакции**. Перед применением на непустой базе рекомендуется `pg_dump` (миграция удаляет колонки). Откат — только восстановлением из дампа.

Новые типы состояний:
- `jobs.state`: `queued`, `running`, `done`, `failed`, `cancelled` — без изменений.
- `parts.state`: добавляется `blocked`; `blocked` разрешён только при `kind='finalize'`.

### 5.1 Изменения таблиц

```sql
-- jobs
ALTER TABLE jobs
  ADD COLUMN task text,
  ADD COLUMN params jsonb,
  ADD COLUMN result jsonb;

UPDATE jobs
SET task = 'monte_carlo@1',
    params = jsonb_build_object('points', points, 'seed', seed, 'chunk', chunk),
    result = CASE WHEN state = 'done'
                  THEN jsonb_build_object(
                         'hits', hits,
                         -- та же целочисленная формула, что и в плагине: half-up, 12 знаков
                         'pi', round(div(8 * hits::numeric * 1000000000000 + points,
                                         2 * points::numeric) / 1000000000000, 12)::text)
             END;

ALTER TABLE jobs
  ALTER COLUMN task SET NOT NULL,
  ALTER COLUMN params SET NOT NULL;
ALTER TABLE jobs DROP COLUMN points, DROP COLUMN seed, DROP COLUMN chunk, DROP COLUMN hits;
ALTER TABLE jobs
  ADD CONSTRAINT jobs_params_object CHECK (jsonb_typeof(params) = 'object'),
  ADD CONSTRAINT jobs_result_object CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
  ADD CONSTRAINT jobs_done_result CHECK ((state = 'done') = (result IS NOT NULL));

-- parts
ALTER TABLE parts
  ADD COLUMN kind text,
  ADD COLUMN payload jsonb,
  ADD COLUMN result jsonb;

UPDATE parts
SET kind = 'part',
    payload = jsonb_build_object('points', points, 'seed', seed),
    result = CASE WHEN state = 'done'
                  THEN jsonb_build_object('hits', hits)
             END;

ALTER TABLE parts
  ALTER COLUMN kind SET NOT NULL,
  ALTER COLUMN payload SET NOT NULL;
ALTER TABLE parts DROP COLUMN points, DROP COLUMN seed, DROP COLUMN hits;
-- без IF EXISTS: отсутствие ограничения с этим именем — ошибка и откат миграции
ALTER TABLE parts DROP CONSTRAINT parts_state_check;
ALTER TABLE parts
  ADD CONSTRAINT parts_state_check CHECK (state IN ('queued','running','done','failed','cancelled','blocked')),
  ADD CONSTRAINT parts_kind_check CHECK (kind IN ('part','finalize')),
  ADD CONSTRAINT parts_blocked_only_finalize CHECK (state <> 'blocked' OR kind = 'finalize'),
  ADD CONSTRAINT parts_payload_object CHECK (jsonb_typeof(payload) = 'object'),
  ADD CONSTRAINT parts_result_object CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
  ADD CONSTRAINT parts_done_result CHECK ((state = 'done') = (result IS NOT NULL));

-- workers
ALTER TABLE workers ADD COLUMN tasks text[] NOT NULL DEFAULT '{}';

-- индексы
-- ready_jobs (rank_key, id) WHERE state IN ('queued','running') остаётся без изменений:
-- ведущая колонка task сломала бы ORDER BY rank_key, id при task = ANY(...).
-- Достаточность подтверждается планом и замером в tests/integration/database.py (раздел 10).
CREATE UNIQUE INDEX one_finalize ON parts(job) WHERE kind = 'finalize';
CREATE INDEX unfinished_parts ON parts(job) WHERE kind = 'part' AND state <> 'done';
```

Имя `parts_state_check` проверяется migrations-тестом на снимке схемы 002 (ограничение с этим именем существует до миграции).

### 5.2 Backfill finalize-строк для существующих задач

```sql
INSERT INTO parts (job, ordinal, kind, payload, state, result)
SELECT j.id,
       COALESCE(max(p.ordinal) + 1, 0),
       'finalize',
       '{}'::jsonb,
       CASE j.state
         WHEN 'done' THEN 'done'
         WHEN 'failed' THEN 'cancelled'
         WHEN 'cancelled' THEN 'cancelled'
         ELSE 'blocked'
       END,
       j.result
FROM jobs j
LEFT JOIN parts p ON p.job = j.id
GROUP BY j.id, j.state, j.result;

-- незавершённые задачи, у которых все обычные части уже done, не должны зависнуть в blocked
UPDATE parts f SET state = 'queued'
FROM jobs j
WHERE f.job = j.id AND f.kind = 'finalize' AND f.state = 'blocked'
  AND j.state IN ('queued','running')
  AND NOT EXISTS (SELECT 1 FROM parts p
                  WHERE p.job = j.id AND p.kind = 'part' AND p.state <> 'done');
```

`attempts` не меняется: `finalize`-строка в `parts` получает те же `one_active_attempt`, `UNIQUE(part, number)`, `number 1..3`, аренду и fencing.

`parts_state_check` (с `'blocked'`) и новые CHECK'и создаются в одной миграции. Старые CHECK'и, затрагивающие `points/seed/hits`, удаляются автоматически при `DROP COLUMN`. Уникальность `ordinal` сохраняется: `finalize` получает ordinal `N`, где `N` — число обычных частей.

## 6. Жизненный цикл задачи

### 6.1 Submit
1. API читает тело (раздел 7), разбирает его, проверяет `task` (известный ключ реестра), `params` (объект), `priority` 0..9, `slots` 1..`WORKER_SLOTS`.
2. Вызывает `validate(params)` плагина; проверяет размер **нормализованных** `params` (`MAX_PARAMS_BYTES`), глубину, отсутствие `\u0000`, float-правила.
3. Вызывает `split(params)` один раз, итерирует не более чем до `MAX_PARTS + 1` элементов; требует 1..`MAX_PARTS`. Для каждого payload проверяет `dict`, сериализацию `allow_nan=False`, глубину, отсутствие `\u0000`, float-правила, размер по элементу и суммарный размер (`MAX_TOTAL_PAYLOAD_BYTES`).
4. Одна транзакция: `INSERT INTO jobs(task, params, priority, slots, rank_key)`; `INSERT` всех `parts(kind='part', ordinal, payload)`; `INSERT` одной строки `kind='finalize', ordinal=N, payload='{}', state='blocked'`. `jobs` в `queued`.
5. Ответ `201 {"id": ...}`.

Любая ошибка до шага 4 не оставляет следов в БД.

### 6.2 Claim
`claim(worker, free)` под блокировкой строки `workers`:
1. `SELECT capacity, tasks FROM workers WHERE id=%s FOR UPDATE`. Пустой `tasks` → ничего не выдаётся.
2. Считает занятые слоты по активным `attempts` воркера; `free = min(free, capacity - reserved)`.
3. `claim.sql` выбирает задачу:
   ```sql
   SELECT j.* FROM jobs j
   WHERE j.state IN ('queued','running')
     AND j.task = ANY(%s)
     AND j.slots <= %s
     AND EXISTS (SELECT FROM parts p WHERE p.job = j.id AND p.state = 'queued')
   ORDER BY j.rank_key, j.id
   LIMIT 1
   FOR UPDATE OF j SKIP LOCKED
   ```
   Параметры: `(tasks, free)`. `FOR UPDATE OF j` не расширяется на `workers`; порядок блокировок `workers → jobs` сохраняется.
4. Берёт `queued`-часть с минимальным `ordinal` (`finalize` имеет наибольший ordinal и становится `queued` только после завершения всех обычных частей); создаёт `attempts(part, worker, slots=job.slots, number=count(*)+1, expires=clock_timestamp()+6s)`; `parts.state='running'`; `jobs.state='running'`, `started=coalesce(started, clock_timestamp())`.
5. Возвращает `PartTask` с полями `job, id, attempt, ordinal, kind, payload, slots, task, params` (join `jobs` или отдельный запрос в той же транзакции).

### 6.3 Выполнение
- Для `kind='part'` дочерний процесс вызывает `compute(params, {"ordinal": ordinal, "payload": payload})`.
- Для `kind='finalize'` родитель:
  1. **Проверка полноты** одним агрегатным запросом по `kind='part'`: все `state='done'` и `result IS NOT NULL`, число строк равно `ordinal` строки `finalize` (то есть числу обычных частей). Размеры этим запросом **не** проверяются: `jsonb::text` не совпадает с канонической сериализацией (пробелы, нормализация чисел).
  2. **Стриминг во входной файл.** Файл пишется как `{"kind":"finalize","task":...,"params":...,"parts":[` … `]}`. Строки читаются короткими автокоммитными запросами по ключу, пачками по `FINALIZE_BATCH_ROWS` (50):
     ```sql
     SELECT ordinal, payload, result FROM parts
     WHERE job = %s AND kind = 'part' AND ordinal > %s
     ORDER BY ordinal LIMIT %s
     ```
     Серверный курсор и долгая транзакция не используются: `done`-части неизменяемы, а долгая транзакция мешала бы продлению аренды. Каждая часть сериализуется канонически и пишется сразу; список в памяти родителя не строится (в памяти только текущая пачка, ограниченная лимитами на часть). Родитель считает фактически записанные байты отдельно для `payload`, для `result` и для файла целиком. Если любая из сумм превышает свой лимит (`MAX_TOTAL_PAYLOAD_BYTES`, `MAX_TOTAL_RESULT_BYTES`, `MAX_FINALIZE_INPUT_BYTES`), стриминг прерывается, попытка закрывается `finish(..., 'failed', detail=...)`.
  3. **Аренда во время стриминга.** После каждой пачки, если с последнего продления прошло не меньше `LEASE_RENEW_INTERVAL` (то же значение, что использует цикл ожидания ребёнка), аренда продлевается. Каждый запрос чтения выполняется с `statement_timeout` = 3 с. Если продление не удалось (аренда истекла, попытка отменена или перевыдана), стриминг прекращается, каталог удаляется, `finish` не вызывается. При исключении БД попытка остаётся на аренде и закрывается через `recover`.
  4. **Контроль перед запуском.** После записи: число записанных частей равно ожидаемому, `ordinal` идут подряд от 0, `os.stat(входной файл).st_size ≤ MAX_FINALIZE_INPUT_BYTES`, и аренда продлена ещё раз. Только после этого запускается ребёнок; если продление не удалось, ребёнок не запускается.
  5. Ребёнок выполняет `finalize(params, parts)`.
- Для обоих видов шагов аренда продлевается, пока ребёнок жив, как сейчас (`attempts.expires = clock_timestamp()+6s` с условием активной попытки и неистёкшей аренды). Если продление не удалось, ребёнок убивается и `finish` не вызывается.

### 6.4 Завершение попытки (`finish`)
`finish(db, part, outcome, result=None, detail=None)`:
1. `SELECT id FROM jobs WHERE id=%s FOR UPDATE`.
2. Читает `kind` части из `parts` (повторного `FOR UPDATE` не требуется — блокировка `jobs` уже сериализует).
3. Условный `UPDATE attempts SET outcome=%s, detail=%s, ended=clock_timestamp() WHERE id=%s AND outcome='active' AND <fencing> RETURNING number` — fencing как сейчас: `done`/`failed` требуют `expires > clock_timestamp()`, `expired` — `expires <= clock_timestamp()`. Нет обновлённой строки → `False`, ничего не публикуется. `number` берётся из `RETURNING`.
4. `outcome != 'done'`:
   - `last = number == 3`; `parts.state = 'failed' if last else 'queued'`;
   - при `last` — **после** обновления `parts` вызывается `terminate(db, job, 'failed')`.
5. `outcome = 'done'`:
   - `UPDATE parts SET state='done', result=%s WHERE id=%s`;
   - если `kind='part'`: если `NOT EXISTS (SELECT 1 FROM parts WHERE job=%s AND kind='part' AND state <> 'done')`, то `UPDATE parts SET state='queued' WHERE job=%s AND kind='finalize' AND state='blocked'` (под тем же lock `jobs`; гонка двух последних частей сериализуется);
   - если `kind='finalize'`: `UPDATE jobs SET state='done', result=%s, ended=clock_timestamp() WHERE id=%s AND state='running'`; ожидается ровно одна обновлённая строка, иначе транзакция откатывается;
   - для `kind='part'` запись `jobs.result` не производится.

`bool_and(state='done')` по всем частям не используется. `finish` повторно проверяет, что `result` — `dict`, укладывается в лимит (`MAX_PART_RESULT_BYTES` / `MAX_FINAL_RESULT_BYTES`), не содержит NUL, не глубже `MAX_JSON_DEPTH` и проходит float-правила (защита в глубину, не только в ребёнке).

### 6.5 `terminate`
```sql
UPDATE jobs SET state=%s, ended=clock_timestamp()
 WHERE id=%s AND state IN ('queued','running');
UPDATE parts SET state='cancelled'
 WHERE job=%s AND state IN ('blocked','queued','running');
UPDATE attempts a SET outcome='cancelled', ended=clock_timestamp()
 FROM parts p
 WHERE a.part=p.id AND p.job=%s AND a.outcome='active';
```
Если первый `UPDATE` не затронул строк (задача уже терминальна), остальные не выполняются. Вызывается из `cancel()` и из `finish()` при третьем провале шага. Уже `done`-части и их результаты сохраняются для аудита (поэтому стриминг `finalize` не требует снимка). `jobs.result` остаётся `NULL` при `failed`/`cancelled`.

### 6.6 Отмена и восстановление
- `cancel(job)` под `FOR UPDATE` на `jobs`: для `queued`/`running` вызывает `terminate(job, 'cancelled')`; повторный вызов возвращает терминальное состояние; несуществующая задача → 404.
- `recover()` находит одну просроченную активную попытку **обычным `SELECT` без блокировок строк** и вызывает `finish(..., 'expired')`. Все блокировки берёт `finish` в порядке `jobs → attempts`; это исключает deadlock с параллельным `finish`/`cancel`. Работает одинаково для `part` и `finalize`: первые две попытки возвращают шаг в `queued`, третья — `failed` + `terminate(job, 'failed')`.
- Старый токен попытки не может опубликовать результат после `expired`/`cancelled`/новой выдачи.

## 7. API

- `POST /jobs`:
  `{"task": "monte_carlo@1", "params": {"points": 1000000, "seed": 42, "chunk": 1000000}, "priority": 0, "slots": 1}`
  - `task`, `params` обязательны; `priority`, `slots` опциональны; неизвестные ключи верхнего уровня → 400;
  - `chunk` теперь часть `params` конкретной задачи;
  - `Content-Length` обязателен (нет → 411); нечисловой, пустой, отрицательный или повторяющийся с разными значениями → 400; больше `MAX_REQUEST_BYTES` (по умолчанию 128 KiB) → 413, тело при этом не читается; читается не более заявленной длины;
  - `json.loads` с `parse_constant`, отвергающим `NaN`/`Infinity`, и `object_pairs_hook`, отвергающим дубликаты ключей; невалидный JSON/UTF-8 → 400;
  - неизвестный `task`/версия → 400; `validate`/`split` `ValueError` → 400; прочие исключения плагина → 500/лог.
- `GET /jobs/{id}`: возвращает строку `jobs` с `task`, `params`, `priority`, `slots`, `state`, `result` (null до `done`), временными метками. Вычисление `pi` в SQL удаляется.
- `GET /jobs/{id}/parts`: **ломающее изменение формата** — ответ `{"items": [...], "next_after": <ordinal|null>}`. Строки `parts` включая `finalize` (`ordinal=N`, `kind='finalize'`), сортировка по `ordinal`. Параметры: `after` (ordinal, исключая), `limit` (по умолчанию и максимум 1000). По умолчанию `payload`/`result` не включаются. `?full=1` добавляет их как JSON, при этом `limit` по умолчанию и максимум — **20** (ответ ≤ ~3 MiB при лимитах 64 KiB на payload и на result). Значение `limit` выше максимума → 400.
- `GET /jobs/{id}/attempts`: добавить `kind` из `parts` (`JOIN parts`), чтобы попытки `finalize` были отличимы. **Ломающее изменение формата** — `{"items": [...], "next_after": <attempt id|null>}`; сортировка по `attempts.id`, параметры `after` (id, исключая) и `limit` (по умолчанию и максимум 500). Поле `detail` ограничено 4000 символов при записи, поэтому страница ≤ ~2 MiB.
- `DELETE /jobs/{id}`, `/health`, `/metrics` — маршруты без изменений; изменения только в `metrics.sql` (раздел 10).

## 8. Воркер и дочерние процессы

- При старте: `INSERT INTO workers(id, capacity, tasks) VALUES(%s,%s,%s) ON CONFLICT(id) DO UPDATE SET capacity=excluded.capacity, tasks=excluded.tasks, seen=now()`. `tasks = sorted(TASKS)`.
- **Heartbeat.** Воркер обновляет `workers.seen` в основном цикле не реже раза в `WORKER_HEARTBEAT_SECONDS` (по умолчанию 5). Если текущая реализация уже обновляет `seen` — не менять; при реализации это нужно проверить, метрика `unserved_jobs` на нём основана.
- **Временные каталоги.** Все каталоги создаются в `WORK_DIR` (по умолчанию `<tempdir>/mini-cluster`) через `tempfile.mkdtemp(prefix=f"mc-{worker_id}-", dir=WORK_DIR)`, права 0700. При старте воркер удаляет только каталоги, у которых одновременно: имя начинается с `mc-{worker_id}-`, это настоящий каталог (не symlink), возраст по `mtime` не меньше `ORPHAN_TMP_MIN_AGE` (по умолчанию 1 ч). Чужие каталоги не трогаются; тесты используют отдельный `WORK_DIR`.
- Каждый шаг выполняется в отдельном `mp.Process` из контекста `mp.get_context("spawn")` с модульной функцией верхнего уровня. Ребёнок не наследует соединение с БД, но наследует переменные окружения родителя (включая учётные данные БД): это не песочница, README не должен утверждать изоляцию. В дочерний процесс передаётся **путь к входному JSON-файлу**; ребёнок пишет **выходной JSON-файл** (во временный файл, затем `os.replace`) и завершается с кодом 0/1:
  - вход: `{"kind": "compute", "task": "...", "params": {...}, "part": {"ordinal": ..., "payload": {...}}}` или `{"kind": "finalize", "task": "...", "params": {...}, "parts": [{"ordinal", "payload", "result"}, ...]}` (для `finalize` файл формирует стриминг, раздел 6.3);
  - выход: `{"ok": true, "result": {...}}` либо `{"ok": false, "error": "...", "traceback": "..."}` (`traceback`/`error` обрезаются до 4000 символов);
  - сериализация — `json.dumps(..., allow_nan=False)`; ребёнок проверяет, что результат — `dict`, без NUL, не глубже `MAX_JSON_DEPTH`, проходит float-правила и не превышает лимит.
- Родитель после выхода процесса: сначала проверяет `exitcode` и `os.stat().st_size` выходного файла (не больше лимита результата + запас на служебные поля), и только потом читает его. При `exitcode == 0` и `ok=true` вызывает `finish(..., 'done', result)`; при ошибке, невалидном/слишком большом файле или `exitcode != 0` (в том числе отрицательном: kill/OOM) — `finish(..., 'failed', detail=...)` с кодом выхода в `detail`. Временный каталог удаляется в `finally`, в том числе при убийстве ребёнка и при прерывании стриминга.
- Рабочий каталог должен находиться на диске/томе; если это tmpfs, он учитывается в `mem_limit` (вход `finalize` до 6 MiB).
- Отсутствие блокирующего `pipe.recv()`/`send()` устраняет deadlock на буфере pipe.
- Ошибки обработки активных шагов, `finish`, чтения результатов и т.п. ловятся в цикле: воркер не падает, пишет лог, попытка остаётся на аренде/закрывается через `recover`. Исключения в `claim`/`recover` также логируются и не убивают процесс воркера. При ошибке соединения с БД — `rollback`/переподключение с экспоненциальным backoff.

## 9. Ограничения и конфигурация

Константы модуля `config.py` (значения по умолчанию, переопределяются переменными окружения). Размеры считаются по канонической сериализации (`sort_keys`, компактные разделители, UTF-8, `ensure_ascii=False`).

| Параметр | Значение по умолчанию | Где проверяется |
|---|---|---|
| `MAX_PARTS` | 10 000 | `split` при submit |
| `MAX_REQUEST_BYTES` | 128 KiB | API, `Content-Length` |
| `MAX_PARAMS_BYTES` | 64 KiB | submit (после `validate`) |
| `MAX_PAYLOAD_BYTES` | 64 KiB на часть | submit |
| `MAX_TOTAL_PAYLOAD_BYTES` | 2 MiB на задачу | submit; повторно при стриминге `finalize` |
| `MAX_JSON_DEPTH` | 32 | submit, дочерний процесс, `finish` |
| `MAX_PART_RESULT_BYTES` | 64 KiB на часть | дочерний процесс / родитель (`stat`) / `finish` |
| `MAX_TOTAL_RESULT_BYTES` | 2 MiB на задачу | стриминг `finalize` (по записанным байтам) |
| `MAX_FINALIZE_INPUT_BYTES` | 6 MiB (входной файл целиком) | стриминг `finalize` + `os.stat` перед запуском ребёнка |
| `MAX_FINAL_RESULT_BYTES` | 1 MiB | дочерний процесс `finalize` / родитель (`stat`) / `finish` |
| `FINALIZE_BATCH_ROWS` | 50 | стриминг `finalize` |
| `FINALIZE_ITEM_OVERHEAD` | 64 B | инвариант конфигурации |
| `WORKER_HEARTBEAT_SECONDS` | 5 | воркер |
| `WORKER_ALIVE_SECONDS` | 30 | `metrics.sql` |
| `WORK_DIR` | `<tempdir>/mini-cluster` | воркер |
| `ORPHAN_TMP_MIN_AGE` | 1 ч | воркер при старте |

**Инвариант лимитов (проверяется при импорте `config.py`, иначе ошибка запуска):**
`MAX_FINALIZE_INPUT_BYTES ≥ MAX_TOTAL_PAYLOAD_BYTES + MAX_TOTAL_RESULT_BYTES + MAX_PARAMS_BYTES + MAX_PARTS × FINALIZE_ITEM_OVERHEAD`.
По умолчанию правая часть ≈ 4.67 MiB (4 MiB данных + 64 KiB `params` + 625 KB обёрток `{"ordinal":…,"payload":…,"result":…},`), лимит 6 MiB даёт запас около 28%. Поэтому задача, прошедшая submit и compute в пределах лимитов, не может провалить `finalize` по размеру входа (проверяется тестом на предельных значениях). Лимит `MAX_TOTAL_RESULT_BYTES` проверяется только на этапе `finalize` (суммировать результаты при каждом `finish` дороже), поэтому его превышение — детерминированная ошибка, которая расходует 3 попытки (ограничение v1).

Превышение на этапе submit → `ValueError` → 400. Превышение на этапе compute/finalize → попытка `failed` с detail (после 3 попыток задача `failed`).

**Обоснование памяти.** `mem_limit: 192m` у воркера. Вход `finalize` в дочернем процессе ≤ 6 MiB JSON; оценка раздувания в объекты Python 6–10× (не измерена) даёт 36–60 MiB данных плюс интерпретатор и импорты ребёнка. Родитель держит только пачку из 50 строк. При `WORKER_SLOTS=2` возможны два одновременных `finalize`; критерий приёмки: сумма пиковых RSS родителя и всех одновременно работающих детей на худших данных ≤ 90% лимита (172 MiB). Значения по умолчанию — начальные. Если калибровка (раздел 12, п. 9) не укладывается, суммы снижаются до 1 MiB + 1 MiB, а `MAX_FINALIZE_INPUT_BYTES` — до 3 MiB (инвариант выше сохраняется); поднимать `mem_limit` в рамках этого изменения не планируется.

Известные ограничения, фиксируемые в README:
- `compute`/`finalize` должны быть детерминированными и без побочных эффектов;
- значения проходят через `jsonb`: float в экспоненциальной записи и `-0.0` отвергаются, точные дробные величины передавать строкой/целым;
- зависший пользовательский код продлевает аренду, пока процесс жив; таймаут задачи отложен; `split` выполняется в процессе API и не ограничен по времени;
- задачи без воркера с подходящим `task` остаются в `queued` и видны в метрике `unserved_jobs`;
- детерминированные ошибки (включая превышение суммарных лимитов результатов) тратят все 3 попытки;
- суммарный объём результатов задачи невелик (2 MiB), крупные результаты не поддерживаются до появления `combine`;
- дочерний процесс — не песочница и наследует окружение воркера.

## 10. SQL-запросы и отчётность

- `mini_cluster/sql/queries/claim.sql` — обновить под `j.task = ANY(%s)` и `j.slots <= %s` (раздел 6.2).
- `metrics.sql`:
  - `queued_parts` считать только для `kind='part'`;
  - `retries` — все попытки с `number>1` (включая finalize; оговорить в README);
  - `queue_length`, `active_jobs`, `mean_wait_seconds`, `mean_runtime_seconds` — на уровне задач без изменений;
  - **новая** `unserved_jobs` — задачи, которые никто не может взять:
    ```sql
    SELECT count(*) FROM jobs j
    WHERE j.state IN ('queued','running')
      AND EXISTS (SELECT 1 FROM parts p WHERE p.job = j.id AND p.state = 'queued')
      AND NOT EXISTS (SELECT 1 FROM workers w
                      WHERE w.seen > now() - make_interval(secs => %s)
                        AND j.task = ANY(w.tasks)
                        AND w.capacity >= j.slots)
    ```
    Параметр — `WORKER_ALIVE_SECONDS`. `/metrics` отдаёт значение как отдельное поле; зависит от heartbeat (раздел 8).
- `statistics.sql`: `completed_parts` и `completed_jobs` считать по `p.kind='part'`; отдельные счётчики finalize-попыток не добавляются.
- `tests/sql/capacity.sql`: семантика прежняя; в README отметить, что finalize-попытки тоже входят в пик слотов.
- `tests/integration/database.py`: обновить параметры `claim.sql` (два параметра), фикстуры INSERT под новые колонки; проверка плана и замер: при нескольких задачах разных `task` (в том числе большом числе задач, которых воркер не обслуживает, и одной обслуживаемой за ними) запрос с `task = ANY(...)` использует `ready_jobs` без `Sort`, а время `claim` укладывается в заданный порог. Если порог не выполняется (головная часть индекса забита чужими задачами), запасной вариант — `ready_jobs(rank_key, id) INCLUDE (task, slots)`; индекс с ведущей `task` не используется.
- `tests/sql/fairness.sql`: обновить INSERT'ы под новую схему и capability-фильтр.

## 11. Затрагиваемые файлы

- `mini_cluster/tasks/__init__.py` — протокол, реестр, `register`.
- `mini_cluster/tasks/monte_carlo.py` — плагин `monte_carlo@1`.
- `mini_cluster/validation.py` — общие проверки JSON/размера/глубины/NUL/float-правил/полей job.
- `mini_cluster/model.py` — удаляется/расщепляется (см. раздел 4).
- `mini_cluster/sql/migrations/003_generic_tasks.sql` — миграция и backfill.
- `mini_cluster/sql/queries/claim.sql`, `metrics.sql`, `statistics.sql`.
- `mini_cluster/scheduler.py` — `submit`, `claim`, `finish`, `terminate`, `cancel`, `recover`.
- `mini_cluster/worker.py` — регистрация capability, heartbeat, file-IPC (spawn), стриминг `finalize` с продлением аренды, `compute`/`finalize`, очистка каталогов, обработка ошибок.
- `mini_cluster/api.py` — новый формат `POST /jobs`, `fetch_job`, пагинация `/parts` и `/attempts` (с `kind`), лимит тела, разбор `Content-Length`.
- `mini_cluster/types.py` — `PartTask`, обобщённые строки, `JobState` (контрактные `PartInput`/`PartResult` остаются в `tasks`).
- `mini_cluster/config.py` — константы лимитов/конфигурация (переопределяются env), проверка инварианта лимитов; `mini_cluster/db.py` не меняет публичный API.
- `compose.yaml`, `.env.example`, `Dockerfile` — при необходимости новые env-переменные воркера/API, `WORK_DIR`.
- `tests/` — обновление всех сценариев и новые тесты (раздел 12).
- `README.md`, `REPORT.md`, `evidence/` — описание контракта, API, инвариантов, результатов.

## 12. План тестирования

Обязательно:
1. **Контракт/валидация:** неизвестный `task`/версия → 400; пустой `split` → 400; >10 000 частей → 400; бесконечный `split` отсекается; `split`, вернувший не-dict/NaN/слишком большой/слишком глубокий payload, строку с `\u0000`, float в экспоненциальной записи (`1e16`, `1e-7`) или `-0.0` → 400; суммарный payload выше `MAX_TOTAL_PAYLOAD_BYTES` → 400; `NaN`, дубликаты ключей и неизвестные поля в теле запроса → 400; `Content-Length`: нет → 411, нечисловой/пустой/отрицательный → 400, слишком большой → 413; `bool`/float вместо int в `points/seed/chunk/priority/slots` → 400.
2. **Реестр:** дубликат `key` и неверный формат `key` (в том числе `name@01`, `name@0`, слишком длинный) падают при импорте; `workers.tasks` заполняется и обновляется при рестарте.
3. **Вторая задача с не-суммным `finalize`** (например, `max`/сортировка/конкатенация): проверяет порядок `PartResult`, передачу `payload`, независимость ядра от Монте-Карло.
4. **Монте-Карло:** прежние unit-тесты `partition`/`count_hits`/валидации перенесены в `tests/test_tasks.py`; интеграционный `smoke` пересчитывает `hits` по seed и сверяет `result.hits`; формат `pi` (12 знаков, half-up) проверяется на граничных значениях; **паритет**: формула миграции (SQL) и `finalize` плагина дают одинаковую строку на наборе `(hits, points)`, включая ведущие нули и округление вверх.
5. **Сквозной поток:** все обычные части → ровно один переход finalize `blocked→queued`; `finalize done` → `jobs.result` и атомарный `state='done'`; `result` null до done; `parts.result` у finalize совпадает с `jobs.result`.
6. **Конкурентность:** две последние обычные части завершаются одновременно — один finalize, нет потери перехода; два воркера не берут одну часть; capability-фильтр (воркер A не берёт задачу B); приоритет/справедливость среди доступных задач; `recover` и `finish`/`cancel` параллельно на одной задаче — без deadlock.
7. **Ретраи/fencing:** `expired` на первой/второй попытке возвращает шаг в `queued`; третий провал → задача `failed`, результат null; старый токен после новой выдачи и после отмены не публикует; fencing для `finalize`; три провала обычной части отменяют `blocked` finalize; `terminate` не меняет уже терминальную задачу.
8. **Отмена:** finalize в `blocked`, `queued`, `running`; отмена во время compute отменяет `blocked` finalize и активные попытки; отмена во время стриминга входа `finalize` прекращает стриминг на ближайшем продлении, ребёнок не запускается, каталог удалён; `done`-части остаются.
9. **Ошибки/размеры/память:**
   - исключение в `compute` пишет трейсбек в `attempts.detail`; невалидный результат (не dict/NaN/NUL/экспоненциальный float) → `failed`; результат больше лимита → `failed` с detail; огромный выходной файл отвергается по `stat` без чтения; kill/OOM ребёнка → `failed` с кодом выхода; воркер не падает; большой результат (больше буфера pipe) проходит без зависания (file-IPC); ребёнок не наследует соединение с БД (`spawn`);
   - **размеры `finalize`:** задача на предельных значениях (суммарный payload = 2 MiB, суммарные результаты = 2 MiB, `params` = 64 KiB, 10 000 частей) проходит `finalize` — подтверждает инвариант лимитов; превышение `MAX_TOTAL_RESULT_BYTES` → `failed` с detail до запуска ребёнка; тест на нарушение инварианта конфигурации (ошибка запуска);
   - **аренда при стриминге:** искусственно замедленное чтение (задержка в БД/фикстуре) дольше одной аренды — аренда продлевается, попытка завершается успешно; если продление не удалось, ребёнок не запускается и `finish` не вызывается;
   - **калибровка памяти (шаг 0 реализации):** на худших данных (10 000 частей, payload и result из множества мелких чисел и коротких строк для максимального раздувания объектов) измеряется пиковый RSS ребёнка и родителя; по результату подтверждаются или снижаются лимиты (раздел 9);
   - **полная загрузка слотов:** при `WORKER_SLOTS=2` и `mem_limit: 192m` два одновременных `finalize` двух разных задач на тех же данных завершаются без OOM; сумма пиковых RSS ≤ 172 MiB;
   - временные каталоги не остаются после успеха, ошибки, отмены и kill; очистка при старте удаляет только каталоги с префиксом воркера и возрастом ≥ `ORPHAN_TMP_MIN_AGE`, чужие и свежие каталоги и symlink'и не трогает.
10. **Миграция:** 003 применяется один раз, повторно — no-op; `parts_state_check` существует на снимке схемы 002; на непустой старой базе после миграции `done`-задачи имеют `task/params/result` (с `pi` строкой в формате плагина) и `finalize done`, `running` — `blocked` (или `queued`, если все части уже `done`), `cancelled/failed` — `cancelled`; старые `attempts` и id сохранены; новые CHECK'и держат `blocked` только у finalize, один finalize на job, `done ↔ result` для jobs и parts; старые unit-тесты `model` перенесены и проходят.
11. **API-модули:**
    - `GET /jobs/{id}` с `result`;
    - `/parts` с `finalize`, пагинацией (`after`, `next_after`) и `full=1`; `limit` выше максимума → 400; **объём:** на 10 001 части с payload/result по 64 KiB страница `full=1` ≤ ~3 MiB, обычная страница не содержит payload/result;
    - `/attempts` с `kind` и пагинацией; **объём:** на задаче с ~30 000 попыток одна страница ≤ 500 строк, обход по `next_after` отдаёт все строки ровно один раз;
    - `DELETE` для всех состояний;
    - `/metrics` и `statistics.sql` на данных с finalize;
    - `unserved_jobs`: растёт, когда нет живого воркера с нужным `task` (или с `capacity ≥ slots`), и уменьшается после появления такого воркера; не считает задачи, у которых нет `queued`-части.
12. **CI/линтеры:** обновить фикстуры `demo.py`, `smoke.py`, `fencing.py`, `migrations.py`, `database.py`, `fairness.sql`, `benchmark.py`, `results.py` (в том числе под новый формат ответов списков); `ruff`, `ty`, `unittest` и сценарии стека проходят.

## 13. Миграция и деплой

- API при старте применяет `003_generic_tasks.sql` через существующий `migrate()` под advisory lock, в одной транзакции. Миграция берёт `ACCESS EXCLUSIVE` на `jobs`/`parts`, поэтому стек должен быть остановлен.
- Перед миграцией на непустой базе — `pg_dump`; откат только восстановлением из дампа.
- Старые воркеры несовместимы с новой схемой; для локального стенда: остановить стек, сделать дамп, пересобрать образы, поднять снова. Миграция переносит существующие задачи; `attempts` старого формата остаются для аудита. После миграции новые воркеры продолжат `queued`/`running`-задачи `monte_carlo@1` (просроченные активные попытки закроет `recover`).
- API и воркеры должны пересобираться из одного коммита/образа, чтобы реестр задач и `workers.tasks` совпадали. При несовпадении задача ждёт подходящего воркера и видна в `unserved_jobs`.
- Клиенты `/jobs/{id}/parts` и `/attempts` обновляются под новый формат ответа (`items`/`next_after`).

## 14. Критерии готовности

- В `scheduler.py`, `worker.py`, `api.py`, `claim.sql`, `finish` не осталось упоминаний Монте-Карло и полей `points/seed/hits` у задач.
- Новая задача добавляется одним модулем в `mini_cluster/tasks/` (атрибут `key` и 4 метода, регистрация декоратором); ядро и SQL не меняются.
- Все инварианты очереди (аренда, fencing, 1 активная попытка, 3 ретрая, отмена, приоритет, слоты, восстановление) покрыты тестами для обычных частей и `finalize`.
- Миграция 003 проверена на непустой базе, включая паритет формата `pi`; `just style`, `just type`, `just test` и интеграционные сценарии CI проходят.
- Калибровка памяти выполнена, итоговые лимиты зафиксированы в `config.py`/README; два одновременных предельных `finalize` проходят под `mem_limit: 192m`.
- Метрика `unserved_jobs` работает и покрыта тестом; план `claim` с `task = ANY(...)` подтверждён `database.py`.
- `README.md`/`REPORT.md` описывают контракт, новый формат API, семантику слотов finalize, ограничения JSON-границы и то, что дочерний процесс не является песочницей.