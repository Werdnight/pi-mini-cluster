# ClusterFlow — вычислительная очередь PostgreSQL

Браузер → Caddy → React/TypeScript (Next.js) и FastAPI → PostgreSQL ← независимые Python-воркеры. Клиент не знает реквизитов БД и не выполняет расчёты. Задачи сохраняются в именованном томе `data`. Стек рассчитан на доверенную учебную сеть: авторизации нет, не публикуйте порт в интернете.

## Чистый запуск

Нужны Docker Engine с Compose v2.39+, `just`, OpenSSL, POSIX shell. Локально устанавливать Python и Node для контейнеров не требуется.

1. В корне чистого репозитория выполните `just init` — создаст `.env` с новым случайным паролем из `.env.example`. Команда не перезаписывает файл. Если `.env` уже занят другим окружением, сохраните его отдельно. При ручной настройке используйте пароль из hex-символов, т.к. собирается PostgreSQL URI. Не меняйте пароль существующего тома только правкой `.env`.
2. `docker compose config -q`, затем `just up`. Дождитесь healthcheck. Мигратор должен завершиться с кодом 0. При изменении параметров повторите `just up`. Не используйте `down -v` для обычного перезапуска.
3. Откройте [панель](http://localhost:8080), [Swagger](http://localhost:8080/docs) или `/openapi.json`. В Docker очередь изначально пустая. В локальном предпросмотре Next есть явно помеченный пример до первой отправки: в настройках его можно отключить. Пример не пишется в БД. Смена периода влияет на график, а не на суммарные показатели.
4. В «Новая задача» укажите 120000000 точек, seed 42, 24 части, один слот. Для этих параметров ожидаются **94 245 492** попадания и π **3,1415164**. Открывайте строки таблицы для просмотра результата, JSON частей, попыток, повторного запуска и отмены. Для испытания отказа используйте гораздо больше точек.
5. `just stats` — SQL и текущие ресурсы, `just logs` — события с ID, `docker compose ps -a` — службы. `just down && just up` — предыдущие ID должны сохраниться. `just down` не удаляет том. Логи stdout/stderr, в том числе Python logging и Caddy, ротирует Docker json-file: `LOG_SIZE` × `LOG_FILES` на контейнер.

### HTTP

```sh
base=http://localhost:8080/api
id=$(curl -fsS "$base/jobs" -H 'Content-Type: application/json' -d '{"kind":"pi","params":{"points":120000000,"seed":42},"parts":24,"slots":1,"priority":1}')
curl -fsS "$base/jobs/$id"
curl -fsS "$base/jobs?state=running&limit=10"
curl -fsS "$base/summary?minutes=60"
# Пока задача активна:
curl -X POST "$base/jobs/$id/cancel"
```

Параметры целочисленные. `points` от 1 до 10¹¹, `seed` от 0 до 2³²−1, `parts` от 1 до min(1000, points), `priority` 0/1/2, `slots` от 1 до CPU_SLOTS **на каждую часть**. Ошибки проверки — 422, отсутствующий ID — 404, повторная отмена — 409. В `/api/summary` время в секундах. Число воркеров WORKERS=3; CPU_SLOTS=4 — логическая ёмкость каждой реплики, WORKER_CPU=1 — квота ядра ОС, WORKER_MEMORY=512m. Слоты — резерв, не обещание ускорения одной части. LEASE=12 секунд, POLL=0.25 секунды, MAX_TRIES=3 включая первую попытку. Параметры действуют на новые контейнеры; не снижайте ёмкость ниже запросов оставшихся в очереди задач.

### Сценарии защиты

- Отправьте 4 млрд точек на 80 частей по 2 слота, затем задания с приоритетами 0 и 2. В деталях проверьте worker и token. Выберите занятую реплику: начало worker совпадает с hostname контейнера. `docker compose ps worker`; `docker stop $(docker compose ps -q worker | head -1)`. Через LEASE и следующий цикл восстановления результат потерянной попытки будет `expired`, новой — `done`. Если воркер успел закончить, увеличьте points и повторите. `docker compose start worker` возвращает реплику. Сравните итог с чистым повтором тех же параметров. Отдельно отмените задачу в работе; для проверки отмены в ожидании остановите все воркеры, отправьте и отмените задачу, затем верните воркеры.
- `docker inspect $(docker compose ps -q worker) --format '{{.Name}} cpu={{.HostConfig.NanoCpus}} memory={{.HostConfig.Memory}} log={{json .HostConfig.LogConfig}}'` — установленные лимиты; `docker stats --no-stream` во время нагрузки — фактическое потребление. Приложите вывод со своей машины.
- В момент отсутствия записей остановите отправку и `docker compose stop worker`. `just backup` создаёт `cluster.dump`, `just restore` поднимает **другой** чистый PostgreSQL на tmpfs, восстанавливает без владельца и выводит хеши обеих копий. Входящий дамп должен быть доверенным. При одновременных heartbeat хеш workers у живой БД изменится. Роль и пароль оригинала в дамп добавлять не нужно. `docker compose start worker`.
- После восстановления — `just plans`, только на тестовой копии. Скрипт временно очищает таблицы, создаёт 100 000 задач и частей, измеряет исходный `backend/sql/claim.sql` и откатывает DDL и данные. Блокировки эксклюзивные. Не запускать на рабочей БД.
- `just trial` создаёт заново **только** БД `trial` экземпляра restore, запускает испытание с SIGKILL, затем 1/2/4 воркера в одном контейнере с общей квотой 2 CPU и 1 GiB. База отдельно. Сохраните оба потока вывода, например `just trial > trial-local.log 2>&1`. `docker compose --profile restore rm -sf restore` удаляет временную копию. `just down` останавливает основной контур.

### Разработка и расширение

- Python 3.11: установите `pip install -r backend/requirements-dev.txt` в виртуальное окружение. Для локального запуска **вне Compose** задайте DATABASE_URL для пустой БД, `python3 backend/migrate.py`, `python3 -m uvicorn api:app --app-dir backend --port 8000`, в отдельных терминалах `python3 backend/worker.py`. Проверки: `just style` (ruff), `just type` (ty), `just test` (юнит-тесты чистых функций), `just check-migrations` (схема на отдельной пустой БД), `PYTHONPATH=backend python3 -m scripts.check_queue` или `just check-queue` (отдельная новая БД `orbit_checks`), `just smoke` (против поднятого стека). Доступ к PostgreSQL инкапсулирован в `backend/repository.py`: SQL и транзакции живут там, а API, scheduler, worker и скрипты работают через `Repository`.
- Node 22: `npm ci`, `just client` экспортирует схему FastAPI и обновляет `frontend/api.ts` через Orval. Не редактируйте генерацию вручную. `API_ORIGIN=http://127.0.0.1:8000 npm run dev` — Next с прокси; DATABASE_URL нужен локальному healthcheck. Без API_ORIGIN у предпросмотра есть встроенный запуск Python на loopback:18741, включая миграцию и WORKERS диспетчеров. Не запускайте второй комплект вручную в этом режиме. В Compose Caddy передаёт `/api/*` сразу в FastAPI, фронтенду пароль не передаётся. Источник DDL — нумерованные SQL-миграции, а не `drizzle-kit push`; Drizzle-модели в `src/db` отражают таблицы для серверного адаптера Next.
- Новая задача: реализуйте протокол `Task` из `backend/core.py`. `split` валидирует JSON и детерминированно создаёт ровно `count` непустых описаний; `run` — чистая CPU-функция одной части; `merge` — быстрая свёртка упорядоченных результатов. Используйте только JSON-совместимые данные без NaN, не модифицируйте параметры. Зарегистрируйте экземпляр под новым версионированным ключом в TASKS и перестройте API и все воркеры. Передавайте ключ в `kind`, вход в `params` через HTTP. Оставляйте старую версию до завершения старых заданий. Форма в браузере специализирована под π. Не принимается исполняемый пользовательский код. Протокол предназначен для независимых частей с одной свёрткой, не для MPI с обменом на каждой итерации.

### Конвейер CI/CD

Проверки описаны один раз — в `Justfile`, и конвейер только вызывает рецепты: `just style`, `just type`, `just frontend`, `just test`, `just check-migrations`, `just check-queue` и `just smoke` значат одно и то же в терминале и в CI. Версии инструментов Python (`ruff 0.17.8`, `ty 1.5.0`, `pre-commit 4.7.0`) закреплены в `backend/requirements-dev.txt`, зависимости фронтенда — в `package-lock.json`. `pre-commit` повторяет стиль и типы до пуша.

`.github/workflows/ci.yml` — конвейер, стадии `check → test → build` и публикация:

| Задача | Стадия | Что делает |
|---|---|---|
| `style` | check | `ruff check` и `ruff format --check` для `backend` |
| `types` | check | `ty check` для `backend` на Python 3.11 — том же, что в образе |
| `frontend` | check | `npm ci`, ESLint и `tsc --noEmit` для Next.js |
| `unit` | test | юнит-тесты: разбиение на части и проверка входных данных |
| `migrations` | test | схема на настоящем Postgres 15: миграции применяются один раз, ограничения и репозиторий работают |
| `queue` | test | приоритеты, слоты, аренды, повторы и отмена на отдельной БД `orbit_checks` |
| `stack` | test | живой стек в Compose: дымовой прогон задачи, суммы частей и сводки |
| `build` | build | сборка образов `backend` и `frontend` как в `docker compose build` |
| `publish` | publish | образы `backend` и `frontend` публикуются в GHCR из ветки `main` после всех проверок |

[Отчёт, результаты и журнал ИИ](report/REPORT.md) · [Миграция](backend/sql/migrations/001.sql) · [Статистика](backend/sql/stats.sql)
