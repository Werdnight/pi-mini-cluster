# Воркер через API: реализация брокера очереди

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Воркер перестаёт обращаться к PostgreSQL: он говорит с API по HTTP, а API становится единственным клиентом базы и брокером очереди.

**Architecture:** Очередь, части, попытки, аренды и fencing остаются в PostgreSQL. API получает внутренние эндпоинты `/work/*`, которые вызывают те же `scheduler.claim / finish / recover`, и эндпоинты `/auth/*` для выпуска токенов. Воркер — HTTP-клиент на стандартной библиотеке; его образ не содержит ни драйвера БД, ни FastAPI. Recovery просроченных попыток переезжает из воркера в фоновую задачу API.

**Tech Stack:** Python 3.12, FastAPI 0.115.6, uvicorn 0.34.0, psycopg 3.2.3, PostgreSQL 17, Docker Compose v2, `just` 1.58.0, `uv` 0.13.7, ruff 0.17.8, ty 1.5.0, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-18-api-broker-design.md` (утверждён 2026-12-18)

## Global Constraints

- Новых зависимостей не добавляем: `fastapi==0.115.6`, `psycopg[binary]==3.2.3`, `uvicorn==0.34.0`, инструменты `ruff==0.17.8`, `ty==1.5.0`. `uv.lock` не меняется.
- Образ `worker` — чистый `python:3.12-slim`: только `model.py` и `worker.py`, связь по HTTP на `urllib`. В образе воркера не должно быть ни `psycopg`, ни `fastapi`, ни `uv`, ни каталога `sql/`.
- Образ `api` — как сейчас: `uv sync --frozen`, `COPY *.py ./`, `COPY sql sql`.
- Токен: `mc_` + 43 символа base64url из 32 случайных байт (итого 46 символов). В БД — только SHA-256 в `bytea`.
- Роли токенов: `worker`, `client`. `/health` — единственный эндпоинт без токена. Остальные: `401` (нет/неверный/отозванный токен), `403` (не та роль).
- `/auth/*` — только с заголовком `X-Admin-Password`, равным `ADMIN_PASSWORD` из `.env`; сравнение постоянного времени.
- Аренда попытки — 6 с; продление и пульс — раз в 1 с; порог «жив» — 6 с; long-poll ждёт до 5 с, страховочная перепроверка — раз в 200 мс.
- Холодный старт — одна команда `just up`: `.env` → `db`+`api` → выпуск токенов → весь стенд.
- Postgres наружу не публикуется: у сервиса `db` нет `ports`.
- Все числа в `REPORT.md` и все файлы в `evidence/` пересобираются на новой архитектуре (задача 10).
- Стиль проекта: одинарные кавычки, строки до 120 символов, комментарии и тексты ошибок по-русски, `ruff format` не переформатирует код (в `pyproject.toml` уже задан `quote-style = "single"`).
- На Windows `just` запускается как `just --shell cmd --shell-arg /c <recipe>`; рецепты в `Justfile` остаются однострочными.

## Review Focus

1. **Токен воркера устарел после ротации** (`just up` перевыпускает токен, а `.env` воркера на другой машине остался со старым) → воркер получает `401` и молчит. Ожидание: воркер печатает `401` с понятным текстом и не крутится вхолостую; `healthcheck` красный.
2. **Две машины с одинаковым hostname** → второй воркер получает `409` и не работает. Ожидание: `409` с текстом «задайте `WORKER_ID`», а не молчание.
3. **`WORKER_TOKEN` пуст** (стенд поднялся, но токен не выпущен) → воркер не должен молча простаивать. Ожидание: воркер завершается с сообщением о недостающем токене.
4. **Клиентский сценарий без `CLIENT_TOKEN`** → все клиентские эндпоинты отвечают `401`. Ожидание: `tests/demo.py` сам подхватывает `.env`, а при отсутствии токена печатает понятное сообщение, а не `KeyError`.
5. **Токен роли `worker` на клиентском эндпоинте** (`GET /metrics`) → должно быть `403`, а не `401`: токен настоящий, роль не та.

Каждая строка Review Focus закреплена тестом в задаче, которой принадлежит код: 1 и 3 — задача 5, 2 — задача 4, 4 — задача 3, 5 — задача 3.

---

### Task 1: Схема токенов

**Files:**
- Create: `sql/003_auth.sql`
- Modify: `tests/migrations.py` (проверки таблицы `tokens` и колонки `workers.token_id`)

**Interfaces:**
- Consumes: `db.migrate()`, `db.one(db, query, params)`, `db.sql(text)` — всё уже есть.
- Produces: таблица `tokens(id, name, role, token_hash, created, revoked)` и колонка `workers.token_id bigint REFERENCES tokens(id)`. Имена используются в задачах 2–4.

- [ ] **Step 1: Написать падающие проверки в `tests/migrations.py`**

Добавить в `main()` после существующей проверки списка миграций:

```python
        for table in ('jobs', 'parts', 'attempts', 'workers', 'tokens'):
            row = db.one(conn, 'SELECT to_regclass(%s) IS NOT NULL AS t', (table,))
            assert row['t'], f'нет таблицы {table}'

        # У воркера появляется ссылка на выпустивший его токен.
        row = db.one(
            conn,
            "SELECT count(*) n FROM information_schema.columns WHERE table_name='workers' AND column_name='token_id'",
        )
        assert row['n'] == 1, 'нет колонки workers.token_id'

        # Роль токена ограничена двумя значениями.
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO tokens(name,role,token_hash) VALUES('bad-role','admin',decode('00','hex'))",
        )
        # Один хеш — один токен.
        db.execute(
            db.sql("INSERT INTO tokens(name,role,token_hash) VALUES('probe','worker',decode('00','hex'))")
        )
        expect(
            conn,
            'UniqueViolation',
            "INSERT INTO tokens(name,role,token_hash) VALUES('probe-2','worker',decode('00','hex'))",
        )
        # Имя токена уникально: выпуск с тем же именем — это ротация, а не вторая строка.
        expect(
            conn,
            'UniqueViolation',
            "INSERT INTO tokens(name,role,token_hash) VALUES('probe','worker',decode('01','hex'))",
        )
        # Ссылка воркера на несуществующий токен — нельзя.
        expect(conn, 'ForeignKeyViolation', "UPDATE workers SET token_id=999999 WHERE id='ci-worker'")
```

Строку `for table in (...)` из текущего файла заменить на новую (со `tokens`), остальное оставить.

- [ ] **Step 2: Убедиться, что проверка падает**

Run: `just check-migrations` (нужен Postgres; локально — `docker compose up -d --wait db`, затем `PGHOST=db` не сработает с хоста: используй `docker compose exec -T db` для БД и `PGHOST=localhost` с опубликованным портом, либо прогоняй проверку в CI-режиме)

Проще: Run в контейнере API после того, как он пересобран: `docker compose exec -T api python - < tests/migrations.py` — но у API нет опубликованного порта БД... Внутри сети Compose у API есть `PGHOST=db`, поэтому скрипт, запущенный внутри контейнера API, подключится к базе.

Expected: FAIL — `AssertionError: нет таблицы tokens` (запрос `to_regclass` вернёт `{'t': False}`).

- [ ] **Step 3: Создать миграцию `sql/003_auth.sql`**

```sql
CREATE TABLE tokens (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name text NOT NULL UNIQUE,
  role text NOT NULL CHECK(role IN ('worker','client')),
  token_hash bytea NOT NULL UNIQUE,
  created timestamptz NOT NULL DEFAULT now(),
  revoked timestamptz
);
-- Воркер помнит, каким токеном он зарегистрирован: один идентификатор
-- принадлежит одному токену, а один токен обслуживает много воркеров.
ALTER TABLE workers ADD COLUMN token_id bigint REFERENCES tokens(id);
```

- [ ] **Step 4: Прогнать проверку вновь**

Run: `docker compose exec -T api python - < tests/migrations.py`
Expected: PASS — `PASS: migrations apply once, constraints hold, repeat apply is a no-op`

- [ ] **Step 5: Закоммитить**

```bash
git add sql/003_auth.sql tests/migrations.py
git commit -m "Add the token table so access can be issued and revoked"
```

---

### Task 2: Модуль `auth.py` — выпуск, проверка и отзыв токенов

**Files:**
- Create: `auth.py`
- Create: `tests/test_auth.py` (юнит-тесты, без базы)
- Create: `tests/auth_db.py` (проверки на настоящей базе)
- Modify: `Justfile` (рецепт `check-auth`)

**Interfaces:**
- Consumes: `db.connect()`, `db.one(db, query, params)`, `db.sql(text)` из `db.py`.
- Produces: модуль `auth.py` с функциями
  - `make_token() -> str` — `mc_` + 43 символа base64url из 32 случайных байт;
  - `token_hash(token: str) -> bytes` — SHA-256 в 32 байта;
  - `admin_ok(password: str) -> bool` — постоянное сравнение с `ADMIN_PASSWORD` из окружения (читается при каждом вызове);
  - `issue(name: str, role: str) -> dict` — `{'id', 'name', 'role', 'token'}`; при том же имени и той же роли отзывает старый токен и выпускает новый; при том же имени и другой роли поднимает `auth.RoleConflict`;
  - `verify(token: str) -> dict | None` — `{'id', 'name', 'role'}` для действительного токена, иначе `None`;
  - `revoke(token_id: int) -> bool` — `True`, если токен был отозван;
  - `list_tokens() -> list[dict]` — список `{'id', 'name', 'role', 'created', 'revoked'}` без хешей;
  - `class RoleConflict(Exception)`.

  Задачи 3 и 4 вызывают ровно эти имена.

- [ ] **Step 1: Написать падающие юнит-тесты `tests/test_auth.py`**

```python
import hashlib
import os
import unittest

import auth


class TokenFormat(unittest.TestCase):
    def test_format(self):
        token = auth.make_token()
        self.assertTrue(token.startswith('mc_'))
        self.assertEqual(len(token), 46)
        self.assertEqual(len(token) - 3, 43)
        self.assertNotIn('=', token)
        self.assertNotIn('+', token)
        self.assertNotIn('/', token)

    def test_tokens_are_unique(self):
        self.assertNotEqual(auth.make_token(), auth.make_token())

    def test_hash_is_sha256(self):
        digest = auth.token_hash('mc_abc')
        self.assertEqual(len(digest), 32)
        self.assertEqual(digest, hashlib.sha256(b'mc_abc').digest())


class AdminPassword(unittest.TestCase):
    def test_exact_match_only(self):
        os.environ['ADMIN_PASSWORD'] = 'secret'
        self.addCleanup(os.environ.pop, 'ADMIN_PASSWORD', None)
        self.assertTrue(auth.admin_ok('secret'))
        self.assertFalse(auth.admin_ok('Secret'))
        self.assertFalse(auth.admin_ok('secret '))
        self.assertFalse(auth.admin_ok(''))

    def test_empty_password_is_never_ok(self):
        os.environ['ADMIN_PASSWORD'] = ''
        self.addCleanup(os.environ.pop, 'ADMIN_PASSWORD', None)
        self.assertFalse(auth.admin_ok(''))


if __name__ == '__main__':
    unittest.main()
```

- [ ] **Step 2: Убедиться, что тесты падают**

Run: `just test`
Expected: FAIL — `ModuleNotFoundError: No module named 'auth'`

- [ ] **Step 3: Реализовать `auth.py`**

Обязательные детали: `make_token` использует `secrets.token_bytes(32)` и `base64.urlsafe_b64encode(...).decode().rstrip('=')`; `token_hash` — `hashlib.sha256(token.encode()).digest()`; `admin_ok` — `hmac.compare_digest(password, os.getenv('ADMIN_PASSWORD', ''))` и сразу `False`, если `ADMIN_PASSWORD` пуст.

`issue(name, role)`:

```python
def issue(name, role):
    if role not in ROLES:
        raise ValueError(f'роль должна быть одной из {ROLES}')
    token = make_token()
    with connect() as db:
        old = db.execute('SELECT id,role FROM tokens WHERE name=%s FOR UPDATE', (name,)).fetchone()
        if old and old['role'] != role:
            raise RoleConflict(name)
        if old:
            db.execute('UPDATE tokens SET revoked=now() WHERE id=%s', (old['id'],))
        row = one(
            db,
            'INSERT INTO tokens(name,role,token_hash) VALUES(%s,%s,%s) RETURNING id,name,role',
            (name, role, token_hash(token)),
        )
    return dict(row, token=token)
```

`verify(token)`:

```python
def verify(token):
    if not token:
        return None
    with connect() as db:
        row = db.execute(
            'SELECT id,name,role FROM tokens WHERE token_hash=%s AND revoked IS NULL',
            (token_hash(token),),
        ).fetchone()
    return row
```

`revoke(token_id)`:

```python
def revoke(token_id):
    with connect() as db:
        row = db.execute(
            'UPDATE tokens SET revoked=now() WHERE id=%s AND revoked IS NULL RETURNING id',
            (token_id,),
        ).fetchone()
    return row is not None
```

`list_tokens()` — `SELECT id,name,role,created,revoked FROM tokens ORDER BY id`, без `token_hash`.

- [ ] **Step 4: Прогнать юнит-тесты**

Run: `just test`
Expected: PASS — все тесты `tests.test_auth` зелёные.

- [ ] **Step 5: Написать проверки на базе `tests/auth_db.py`**

```python
"""Выпуск, ротация и отзыв токенов на настоящей базе."""

import auth
import db


def main():
    issued = auth.issue('probe-worker', 'worker')
    assert issued['token'].startswith('mc_')
    found = auth.verify(issued['token'])
    assert found and found['name'] == 'probe-worker' and found['role'] == 'worker'

    # Тот же отозванный токен больше не работает.
    assert auth.verify(issued['token'] + 'x') is None

    # Повторный выпуск с тем же именем и ролью — ротация: секрет новый, старый мёртв.
    again = auth.issue('probe-worker', 'worker')
    assert again['token'] != issued['token']
    assert auth.verify(issued['token']) is None
    assert auth.verify(again['token'])['id'] == again['id']

    # То же имя с другой ролью — конфликт, а не ротация.
    try:
        auth.issue('probe-worker', 'client')
        raise AssertionError('конфликт ролей не замечен')
    except auth.RoleConflict:
        pass

    # Отзыв.
    assert auth.revoke(again['id'])
    assert auth.verify(again['token']) is None
    assert not auth.revoke(again['id'])

    # В базе лежит только хеш.
    with db.connect() as conn:
        row = db.one(conn, 'SELECT token_hash FROM tokens WHERE name=%s', ('probe-worker',))
        assert row['token_hash'] == auth.token_hash(again['token'])
        rows = conn.execute('SELECT * FROM tokens WHERE name=%s', ('probe-worker',)).fetchall()
        assert rows
        for r in rows:
            assert issued['token'] not in str(list(r.values()))
            assert again['token'] not in str(list(r.values()))

    # В списке токенов нет хешей.
    listed = auth.list_tokens()
    assert any(t['name'] == 'probe-worker' for t in listed)
    for t in listed:
        assert 'token_hash' not in t and 'token' not in t

    print('PASS: issued, rotated, role conflict, revoked, only the hash is stored')


if __name__ == '__main__':
    main()
```

- [ ] **Step 6: Прогнать проверку на базе**

Run (внутри контейнера API, где заданы `PG*`): `docker compose exec -T api python - < tests/auth_db.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'auth'` (образ ещё не пересобран) → пересобери образ: `docker compose build api` → снова → Expected: PASS.

- [ ] **Step 7: Добавить рецепт `check-auth` в `Justfile`**

```
# Токены на настоящем Postgres: выпуск, ротация, отзыв, в базе только хеш.
check-auth:
    uv run python -m tests.auth_db
```

- [ ] **Step 8: Закоммитить**

```bash
git add auth.py tests/test_auth.py tests/auth_db.py Justfile
git commit -m "Issue, rotate and revoke tokens with only the hash stored"
```

---

### Task 3: Аутентификация API — клиентские эндпоинты и `/auth/*`

**Files:**
- Modify: `api.py` (зависимости аутентификации, `/auth/tokens`, защита `/jobs*` и `/metrics`)
- Modify: `compose.yaml` (в сервис `api` добавить `ADMIN_PASSWORD`)
- Modify: `tests/demo.py` (загрузка `.env`, заголовок `Authorization`)
- Modify: `tests/smoke.py` (наследует помощники `tests.demo`)
- Create: `tests/auth_http.py` (HTTP-проверки, выполняется внутри контейнера API)

**Interfaces:**
- Consumes: `auth.verify`, `auth.admin_ok`, `auth.issue`, `auth.revoke`, `auth.list_tokens`, `auth.RoleConflict` из задачи 2.
- Produces:
  - `api.require(*roles)` — зависимость FastAPI, возвращает `{'id', 'name', 'role'}`; `401` без корректного Bearer-токена, `403` при неподходящей роли;
  - `api.require_admin(request)` — зависимость FastAPI, проверяет `X-Admin-Password`, `401` при неверном;
  - эндпоинты `POST /auth/tokens` (`201`), `GET /auth/tokens` (`200`), `DELETE /auth/tokens/{id}` (`204`);
  - `tests.demo.load_env()`, `tests.demo.client_token()`, `tests.demo.admin_password()`, `tests.demo.issue_token(name, role)`, `tests.demo.api(path, body=None, method=None, token=None)` — задачи 4, 5, 6, 10 используют их.

- [ ] **Step 1: Подготовить стенд**

В `.env` дописать строку `ADMIN_PASSWORD=<любое_непустое_значение>` (до задачи 6 это делается вручную). Пересобрать и поднять: `docker compose up -d --build --wait db api`.

- [ ] **Step 2: Написать падающий HTTP-тест `tests/auth_http.py`**

Скрипт выполняется внутри контейнера API: там есть `ADMIN_PASSWORD` в окружении и доступ к базе.

```python
"""Аутентификация API: роли, администратор, ротация, отзыв, только хеш в базе."""

import json
import os
import urllib.error
import urllib.request

import db

BASE = 'http://127.0.0.1:8000'
ADMIN = os.environ['ADMIN_PASSWORD']


def call(method, path, body=None, headers=None):
    request = urllib.request.Request(
        BASE + path,
        None if body is None else json.dumps(body).encode(),
        method=method,
        headers=headers or {},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


def admin(headers=None):
    return {'X-Admin-Password': ADMIN, **(headers or {})}


def main():
    # Админский пароль.
    assert call('POST', '/auth/tokens', {'name': 'x', 'role': 'worker'})[0] == 401
    assert call('POST', '/auth/tokens', {'name': 'x', 'role': 'worker'}, {'X-Admin-Password': 'wrong'})[0] == 401

    # Выпуск.
    status, issued = call('POST', '/auth/tokens', {'name': 'auth-test-worker', 'role': 'worker'}, admin())
    assert status == 201, status
    token = issued['token']
    assert token.startswith('mc_') and len(token) == 46
    assert issued['role'] == 'worker'

    # Список без хешей и секретов.
    status, listed = call('GET', '/auth/tokens', headers=admin())
    assert status == 200
    assert any(t['name'] == 'auth-test-worker' for t in listed['tokens'])
    for t in listed['tokens']:
        assert 'token_hash' not in t and 'token' not in t

    # Без токена — 401, с токеном не той роли — 403.
    assert call('GET', '/metrics')[0] == 401
    status, _ = call('GET', '/metrics', headers={'Authorization': f'Bearer {token}'})
    assert status == 403, status

    # Схема API остаётся открытой: она описывает форму запросов и не выдаёт данных.
    assert call('GET', '/openapi.json')[0] == 200

    # Клиентский токен работает на клиентском эндпоинте.
    status, client = call('POST', '/auth/tokens', {'name': 'auth-test-client', 'role': 'client'}, admin())
    assert status == 201
    status, metrics = call('GET', '/metrics', headers={'Authorization': f'Bearer {client["token"]}'})
    assert status == 200, status
    assert 'queue_length' in metrics

    # Ротация: тот же отвод и та же роль — новый секрет, старый мёртв.
    status, rotated = call('POST', '/auth/tokens', {'name': 'auth-test-client', 'role': 'client'}, admin())
    assert status == 201 and rotated['token'] != client['token']
    assert call('GET', '/metrics', headers={'Authorization': f'Bearer {client["token"]}'})[0] == 401
    assert call('GET', '/metrics', headers={'Authorization': f'Bearer {rotated["token"]}'})[0] == 200

    # То же имя с другой ролью — конфликт.
    status, _ = call('POST', '/auth/tokens', {'name': 'auth-test-client', 'role': 'worker'}, admin())
    assert status == 409, status

    # Неизвестная роль — 400.
    assert call('POST', '/auth/tokens', {'name': 'bad', 'role': 'admin'}, admin())[0] == 400

    # Отзыв.
    assert call('DELETE', f'/auth/tokens/{rotated["id"]}', headers=admin())[0] == 204
    assert call('GET', '/metrics', headers={'Authorization': f'Bearer {rotated["token"]}'})[0] == 401

    # В базе лежит только хеш.
    with db.connect() as conn:
        row = db.one(conn, 'SELECT token_hash FROM tokens WHERE name=%s', ('auth-test-client',))
        assert row['token_hash'] != client['token'].encode()
        rows = conn.execute('SELECT * FROM tokens WHERE name=%s', ('auth-test-client',)).fetchall()
        for r in rows:
            assert client['token'] not in str(list(r.values()))
            assert rotated['token'] not in str(list(r.values()))

    print('PASS: admin password, roles, rotation, conflict, revoke, only the hash is stored')


if __name__ == '__main__':
    main()
```

- [ ] **Step 3: Убедиться, что тест падает**

Run: `docker compose exec -T api python - < tests/auth_http.py`
Expected: FAIL — `AssertionError: 404 != 401` (эндпоинтов `/auth/tokens` ещё нет; `/auth/tokens` сейчас отвечает `404`).

- [ ] **Step 4: Ввести аутентификацию в `api.py`**

Добавить импорт `from auth import RoleConflict, admin_ok, issue, list_tokens, revoke, verify`.

Зависимости FastAPI:

```python
def require(*roles):
    """Роли, которым открыт эндпоинт; токен — в заголовке Authorization."""

    async def dependency(request: Request):
        header = request.headers.get('authorization', '')
        if not header.startswith('Bearer '):
            raise HTTPException(401, 'требуется токен в заголовке Authorization')
        row = verify(header[len('Bearer ') :].strip())
        if row is None:
            raise HTTPException(401, 'токен недействителен или отозван')
        if roles and row['role'] not in roles:
            raise HTTPException(403, f'роль {row["role"]} не допущена здесь')
        return row

    return dependency


async def require_admin(request: Request):
    if not admin_ok(request.headers.get('x-admin-password', '')):
        raise HTTPException(401, 'неверный пароль администратора')
    return True
```

Все существующие клиентские эндпоинты получают параметр `token: dict = Depends(require('client'))`: `POST /jobs`, `DELETE /jobs/{job}`, `GET /jobs/{job}`, `GET /jobs/{job}/attempts`, `GET /jobs/{job}/parts`, `GET /metrics`. `/health` остаётся без токена.

Эндпоинты администратора:

```python
@app.post('/auth/tokens')
async def create_token(request: Request, admin: bool = Depends(require_admin)):
    try:
        data = json.loads(await request.body())
        issued = issue(data['name'], data['role'])
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        return error(400, f'ожидается {{name, role}}: {exc}')
    except ValueError as exc:
        return error(400, str(exc))
    except RoleConflict:
        return error(409, 'токен с таким именем уже есть с другой ролью')
    return reply(201, issued)


@app.get('/auth/tokens')
def get_tokens(admin: bool = Depends(require_admin)):
    return reply(200, {'tokens': list_tokens()})


@app.delete('/auth/tokens/{token_id}')
def delete_token(token_id: int, admin: bool = Depends(require_admin)):
    if not revoke(token_id):
        return error(404, 'неизвестный токен')
    return Response(status_code=204)
```

`issue` может поднять `psycopg` ошибку при гонке — не обрабатывать отдельно.

- [ ] **Step 5: Прогнать HTTP-тест**

Run: `docker compose exec -T api python - < tests/auth_http.py`
Expected: PASS — `PASS: admin password, roles, rotation, conflict, revoke, only the hash is stored`

- [ ] **Step 6: Научить клиентские сценарии ходить с токеном**

В `tests/demo.py` добавить:

```python
def load_env():
    """Значения из `.env` — там, где переменная окружения не задана."""
    path = Path('.env')
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env()


def client_token():
    return os.getenv('CLIENT_TOKEN', '')


def admin_password():
    return os.getenv('ADMIN_PASSWORD', '')
```

Изменить `api()`:

```python
def api(path, body=None, method=None, token=None):
    headers = {}
    secret = token if token is not None else client_token()
    if secret:
        headers['Authorization'] = f'Bearer {secret}'
    req = urllib.request.Request(
        BASE + path,
        None if body is None else json.dumps(body).encode(),
        method=method,
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)
```

Добавить выпуск токена из сценария:

```python
def issue_token(name, role):
    request = urllib.request.Request(
        BASE + '/auth/tokens',
        json.dumps({'name': name, 'role': role}).encode(),
        method='POST',
        headers={'X-Admin-Password': admin_password(), 'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(request, timeout=10) as r:
        return json.load(r)['token']
```

В `tests/demo.py` в начале `demo()` добавить проверку:

```python
    if not client_token():
        raise SystemExit('нет CLIENT_TOKEN: выполните `just up`, чтобы выпустить токены')
```

- [ ] **Step 7: Проверить, что клиентские сценарии работают с токеном**

Выпустить токен и проверить вручную: `docker compose exec -T api python -c "import auth; print(auth.issue('local-client','client')['token'])"` → положить в `.env` как `CLIENT_TOKEN=` → `docker compose up -d --wait` → `uv run python -m tests.smoke`
Expected: PASS — `PASS: health, deterministic result, worker death does not lose the job`

- [ ] **Step 8: Проверить, что сценарий без токена объясняет причину**

Run: переименовать `.env` во временный файл, выполнить `uv run python -m tests.demo` (в окружении `CLIENT_TOKEN` не задан), вернуть `.env` на место.
Expected: `SystemExit` с текстом «нет CLIENT_TOKEN: выполните `just up`, чтобы выпустить токены» — не `KeyError` и не `HTTPError 401`.

- [ ] **Step 9: Добавить `ADMIN_PASSWORD` в `compose.yaml`**

В `x-env` (общий для `api`) добавить строку:

```yaml
  ADMIN_PASSWORD: ${ADMIN_PASSWORD:?Set ADMIN_PASSWORD in .env}
```

- [ ] **Step 10: Закоммитить**

```bash
git add api.py compose.yaml tests/demo.py tests/smoke.py tests/auth_http.py
git commit -m "Require a token for every endpoint except health"
```

---

### Task 4: Протокол воркера — `/work/*` и recovery в API

**Files:**
- Modify: `api.py` (`/work/register`, `/work/claim`, `/work/renew`, `/work/complete`, `/work/status`, фоновая задача recovery, `WAKE`-событие)
- Modify: `scheduler.py` (`recover()` дренирует все просроченные попытки; новая `renew(worker, attempts)`; константа `LEASE_SECONDS`)
- Create: `tests/work.py` (протокол воркера, сценарий с хоста)

**Interfaces:**
- Consumes: `scheduler.claim(worker, free)`, `scheduler.finish(db, part, outcome, hits=None, detail=None)`, `scheduler.LEASE`; `auth.verify` из задач 2–3.
- Produces: протокол, на который рассчитан воркер из задачи 5.
  - `POST /work/register` — тело `{'worker': str, 'capacity': int}`; ответ `200 {'worker', 'capacity'}`; `409`, если идентификатор принадлежит другому токену, с текстом «задайте `WORKER_ID`»;
  - `POST /work/claim` — тело `{'worker': str, 'free': int}`; ответ `200 {'attempt', 'job', 'part', 'points', 'seed', 'slots', 'lease'}`, либо `204`, если работы нет;
  - `POST /work/renew` — тело `{'worker': str, 'attempts': [int]}`; ответ `200 {'alive': [int], 'gone': [int]}`;
  - `POST /work/complete` — тело `{'worker': str, 'attempt': int, 'outcome': 'done'|'failed', 'hits'?: int, 'detail'?: str}`; ответ `200 {'accepted': bool}`;
  - `GET /work/status?worker=<id>` — ответ `200 {'worker', 'seen', 'alive'}`;
  - `scheduler.LEASE_SECONDS = 6`;
  - `scheduler.renew(worker: str, attempts: list[int]) -> tuple[list[int], list[int]]` — возвращает `(alive, gone)`;
  - `scheduler.recover() -> int` — число закрытых просроченных попыток.

- [ ] **Step 1: Написать падающий сценарий `tests/work.py`**

Скрипт работает с хоста: он останавливает штатные воркеры, чтобы никто не забрал работу, и возвращает их в `finally`.

```python
"""Протокол воркера: регистрация, выдача, продление, завершение, чужие попытки."""

import json
import os
import time
import urllib.error
import urllib.request

from tests.demo import BASE, api, cmd, issue_token, load_env

load_env()


def work(method, path, body=None, token=None):
    request = urllib.request.Request(
        BASE + path,
        None if body is None else json.dumps(body).encode(),
        method=method,
        headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
            return response.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


def main():
    worker_token = issue_token('work-test-worker', 'worker')
    other_token = issue_token('work-test-other', 'worker')
    name = 'work-test-worker-1'

    # Регистрация.
    assert work('POST', '/work/register', {'worker': name, 'capacity': 2}, worker_token)[0] == 200
    # Тот же идентификатор под другим токеном — 409 с подсказкой.
    status, payload = work('POST', '/work/register', {'worker': name, 'capacity': 2}, other_token)
    assert status == 409, status
    assert 'WORKER_ID' in payload['error']
    # Второй воркер под своим токеном регистрируется штатно.
    assert work('POST', '/work/register', {'worker': 'work-test-other-1', 'capacity': 2}, other_token)[0] == 200

    cmd('docker', 'compose', 'stop', 'worker')
    try:
        # Пустая очередь — 204.
        assert work('POST', '/work/claim', {'worker': name, 'free': 2}, worker_token)[0] == 204

        # С задачей — 200 с параметрами части.
        job = api('/jobs', {'points': 1000, 'seed': 42, 'chunk': 1000})['id']
        status, part = work('POST', '/work/claim', {'worker': name, 'free': 2}, worker_token)
        assert status == 200, status
        assert part['job'] == job and part['points'] == 1000
        assert part['seed'] >= 0 and part['slots'] == 1 and part['lease'] == 6
        attempt = part['attempt']

        # Продление: своя попытка жива.
        status, renewed = work('POST', '/work/renew', {'worker': name, 'attempts': [attempt]}, worker_token)
        assert status == 200 and renewed['alive'] == [attempt] and renewed['gone'] == []

        # Чужой воркер не может закрыть чужую попытку.
        status, _ = work(
            'POST', '/work/complete', {'worker': 'work-test-other-1', 'attempt': attempt, 'outcome': 'done', 'hits': 1}, other_token
        )
        assert status == 403, status

        # Незарегистрированный идентификатор — нельзя оперировать.
        status, _ = work('POST', '/work/claim', {'worker': 'nobody-here', 'free': 1}, worker_token)
        assert status == 409, status

        # Завершение.
        status, done = work(
            'POST', '/work/complete', {'worker': name, 'attempt': attempt, 'outcome': 'done', 'hits': 7}, worker_token
        )
        assert status == 200 and done['accepted'] is True

        # Повторное завершение той же попытки — результат уже не публикуется.
        status, again = work(
            'POST', '/work/complete', {'worker': name, 'attempt': attempt, 'outcome': 'done', 'hits': 7}, worker_token
        )
        assert status == 200 and again['accepted'] is False

        # Исход `expired` воркер не выставляет.
        status, _ = work(
            'POST', '/work/complete', {'worker': name, 'attempt': attempt, 'outcome': 'expired'}, worker_token
        )
        assert status == 400, status

        # Пульс без попыток — воркер жив.
        status, state = work('GET', f'/work/status?worker={name}', token=worker_token)
        assert status == 200 and state['alive'] is True and state['seen']

        # Задача посчитана.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            row = api(f'/jobs/{job}')
            if row['state'] == 'done':
                break
            time.sleep(0.1)
        assert row['state'] == 'done', row
    finally:
        cmd('docker', 'compose', 'start', 'worker')

    print('PASS: register, claim, renew, complete, ownership, status')


if __name__ == '__main__':
    main()
```

- [ ] **Step 2: Убедиться, что сценарий падает**

Run: `uv run python -m tests.work`
Expected: FAIL — `AssertionError: 404 != 200` (эндпоинтов `/work/*` ещё нет).

- [ ] **Step 3: Изменить `scheduler.py`**

Добавить константу и переписать `recover`:

```python
LEASE_SECONDS = 6
LEASE = f"clock_timestamp()+interval '{LEASE_SECONDS} seconds'"
```

```python
def recover():
    """Закрыть все просроченные активные попытки, каждую — в своей транзакции.

    Возвращает число закрытых попыток: столько работы появилось заново.
    """
    with connect() as db:
        rows = db.execute(
            """SELECT a.id AS attempt,p.job,p.id FROM attempts a JOIN parts p ON p.id=a.part
            WHERE a.outcome='active' AND a.expires<=clock_timestamp() ORDER BY a.expires"""
        ).fetchall()
    closed = 0
    for row in rows:
        with connect() as db:
            if finish(db, dict(row), 'expired', detail='lease expired'):
                closed += 1
    return closed
```

Добавить:

```python
def renew(worker, attempts):
    """Продлить аренды перечисленных попыток; вернуть (alive, gone).

    Попытка продлевается, только если она принадлежит этому воркеру, ещё
    активна и её аренда не истекла. Всё остальное — `gone`.
    """
    alive, gone = [], []
    with connect() as db:
        db.execute('UPDATE workers SET seen=now() WHERE id=%s', (worker,))
        for attempt in attempts:
            row = db.execute(
                f"UPDATE attempts SET expires={LEASE} WHERE id=%s AND worker=%s"
                " AND outcome='active' AND expires>clock_timestamp() RETURNING id",
                (attempt, worker),
            ).fetchone()
            (alive if row else gone).append(attempt)
    return alive, gone
```

- [ ] **Step 4: Добавить `/work/*` в `api.py`**

Импорты: `import asyncio`, `import time`, `from fastapi import Depends`, `from scheduler import LEASE_SECONDS, cancel, claim, finish, recover, submit`.

Состояние и событие:

```python
WAKE = asyncio.Event()
LOOP = None
CLAIM_WAIT = 5.0
CLAIM_POLL = 0.2
ALIVE_SECONDS = 6


def wake():
    """Разбудить ожидающих выдачу; безопасно из любого потока."""
    if LOOP is None:
        return
    try:
        LOOP.call_soon_threadsafe(WAKE.set)
    except RuntimeError:
        pass
```

В `lifespan`:

```python
@asynccontextmanager
async def lifespan(app):
    global LOOP
    migrate()
    LOOP = asyncio.get_running_loop()
    task = asyncio.create_task(recovery_loop())
    try:
        yield
    finally:
        task.cancel()


async def recovery_loop():
    """Освобождать просроченные попытки и будить ожидающих выдачу."""
    while True:
        try:
            closed = await run_in_threadpool(recover)
            if closed:
                wake()
        except Exception as exc:  # noqa: BLE001 — фоновая задача не должна падать
            print(f'recovery failed: {exc}', flush=True)
        await asyncio.sleep(1)
```

Вспомогательное:

```python
def worker_row(worker):
    """Строка воркера и её токен; None, если воркер не зарегистрирован."""
    with connect() as db:
        return db.execute('SELECT id,capacity,token_id,seen FROM workers WHERE id=%s', (worker,)).fetchone()


def require_own_worker(worker, token_id):
    """Идентификатор воркера должен принадлежать токену, который пришёл."""
    row = worker_row(worker)
    if row is None:
        raise HTTPException(409, 'воркер не зарегистрирован: сначала POST /work/register')
    if row['token_id'] != token_id:
        raise HTTPException(403, 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID')
    return row
```

Эндпоинты. Все они `async def` (тело читается через `await request.body()`), а обращения к базе выполняются в пуле потоков — psycopg синхронный:

```python
def register_worker(name, capacity, token_id):
    """Зарегистрировать воркера; вернуть (код, тело)."""
    with connect() as db:
        row = db.execute('SELECT id,token_id FROM workers WHERE id=%s FOR UPDATE', (name,)).fetchone()
        if row is None:
            try:
                db.execute(
                    'INSERT INTO workers(id,capacity,token_id) VALUES(%s,%s,%s)',
                    (name, capacity, token_id),
                )
            except UniqueViolation:
                db.rollback()
                return 409, {'error': 'идентификатор воркера занят: задайте WORKER_ID'}
        elif row['token_id'] is None:
            db.execute(
                'UPDATE workers SET capacity=%s,token_id=%s,seen=now() WHERE id=%s',
                (capacity, token_id, name),
            )
        elif row['token_id'] == token_id:
            db.execute('UPDATE workers SET capacity=%s,seen=now() WHERE id=%s', (capacity, name))
        else:
            return 409, {'error': 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID'}
    return 200, {'worker': name, 'capacity': capacity}


def complete_attempt(name, attempt, outcome, hits, detail):
    """Закрыть попытку; вернуть (код, тело)."""
    with connect() as db:
        row = db.execute(
            'SELECT a.id AS attempt,a.worker,a.part,p.job,p.points'
            ' FROM attempts a JOIN parts p ON p.id=a.part WHERE a.id=%s',
            (attempt,),
        ).fetchone()
    if row is None:
        return 404, {'error': 'неизвестная попытка'}
    if row['worker'] != name:
        return 403, {'error': 'попытка принадлежит другому воркеру'}
    if outcome == 'done' and (not isinstance(hits, int) or not 0 <= hits <= row['points']):
        return 400, {'error': 'hits должен быть целым от 0 до числа точек части'}
    part = {'job': row['job'], 'id': row['part'], 'attempt': row['attempt']}
    with connect() as db:
        accepted = finish(db, part, outcome, hits, detail)
    return 200, {'accepted': bool(accepted)}


@app.post('/work/register')
async def work_register(request: Request, token: dict = Depends(require('worker'))):
    try:
        data = json.loads(await request.body())
        name, capacity = data['worker'], int(data['capacity'])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, capacity}}: {exc}')
    if not name or capacity < 1:
        return error(400, 'worker и capacity обязательны')
    status, payload = await run_in_threadpool(register_worker, name, capacity, token['id'])
    return reply(status, payload)


@app.post('/work/claim')
async def work_claim(request: Request, token: dict = Depends(require('worker'))):
    try:
        data = json.loads(await request.body())
        name, free = data['worker'], int(data['free'])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, free}}: {exc}')
    await run_in_threadpool(require_own_worker, name, token['id'])
    deadline = time.monotonic() + CLAIM_WAIT
    while True:
        WAKE.clear()
        part = await run_in_threadpool(claim, name, free)
        if part:
            return reply(
                200,
                {
                    'attempt': part['attempt'],
                    'job': part['job'],
                    'part': part['id'],
                    'points': part['points'],
                    'seed': part['seed'],
                    'slots': part['slots'],
                    'lease': LEASE_SECONDS,
                },
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return Response(status_code=204)
        try:
            await asyncio.wait_for(WAKE.wait(), timeout=min(CLAIM_POLL, remaining))
        except asyncio.TimeoutError:
            pass


@app.post('/work/renew')
async def work_renew(request: Request, token: dict = Depends(require('worker'))):
    try:
        data = json.loads(await request.body())
        name = data['worker']
        attempts = [int(a) for a in data.get('attempts', [])]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, attempts}}: {exc}')
    await run_in_threadpool(require_own_worker, name, token['id'])
    alive, gone = await run_in_threadpool(renew, name, attempts)
    return reply(200, {'alive': alive, 'gone': gone})


@app.post('/work/complete')
async def work_complete(request: Request, token: dict = Depends(require('worker'))):
    try:
        data = json.loads(await request.body())
        name = data['worker']
        attempt = int(data['attempt'])
        outcome = data['outcome']
        hits = data.get('hits')
        detail = data.get('detail')
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        return error(400, f'ожидается {{worker, attempt, outcome}}: {exc}')
    if outcome not in ('done', 'failed'):
        return error(400, 'исход может быть только done или failed')
    await run_in_threadpool(require_own_worker, name, token['id'])
    status, payload = await run_in_threadpool(complete_attempt, name, attempt, outcome, hits, detail)
    if status == 200 and payload.get('accepted') and outcome != 'done':
        wake()
    return reply(status, payload)


@app.get('/work/status')
async def work_status(request: Request, token: dict = Depends(require('worker'))):
    name = request.query_params.get('worker', '')
    row = await run_in_threadpool(worker_row, name)
    if row is not None and row['token_id'] != token['id']:
        raise HTTPException(403, 'идентификатор воркера принадлежит другому токену: задайте WORKER_ID')
    alive = bool(row) and row['seen'] > datetime.now(timezone.utc) - timedelta(seconds=ALIVE_SECONDS)
    return reply(200, {'worker': name, 'seen': row['seen'] if row else None, 'alive': alive})
```

Дополнительные импорты в `api.py`: `import asyncio`, `import time`, `from datetime import datetime, timedelta, timezone`, `from fastapi import Depends`, `from psycopg.errors import UniqueViolation`, `from scheduler import LEASE_SECONDS, cancel, claim, finish, recover, submit`.

Будить ожидающих при появлении работы: в `create_job` после `submit` вызвать `wake()`, в `delete_job` после `cancel` вызвать `wake()`.

- [ ] **Step 5: Прогнать сценарий протокола**

Run: `uv run python -m tests.work`
Expected: FAIL на первом обращении к `/work/register` раньше, чем эндпоинты появятся в работающем контейнере → пересобери стенд: `docker compose up -d --build --wait db api worker` → снова → Expected: PASS — `PASS: register, claim, renew, complete, ownership, status`

- [ ] **Step 6: Проверить, что recovery в API действительно работает**

Run: `docker compose exec -T api python -c "from scheduler import recover; print(recover())"`
Expected: `0` (просроченных попыток нет) — команда возвращает целое, а не `None`.

- [ ] **Step 7: Закоммитить**

```bash
git add api.py scheduler.py tests/work.py
git commit -m "Expose the worker protocol and move lease recovery into the API"
```

---

### Task 5: Воркер на HTTP и тонкий образ

**Files:**
- Modify: `worker.py` (полностью переписать)
- Modify: `Dockerfile` (стадия `worker` — чистый `python:3.12-slim`)
- Modify: `compose.yaml` (окружение воркера: `API_URL`, `WORKER_TOKEN`, `WORKER_ID`, `WORKER_CA` вместо `PG*`)

**Interfaces:**
- Consumes: протокол `/work/*` из задачи 4.
- Produces: образ `worker` без `psycopg`; переменные `API_URL` (по умолчанию `http://api:8000`), `WORKER_TOKEN`, `WORKER_ID` (по умолчанию имя хоста), `WORKER_SLOTS` (по умолчанию 2), `WORKER_CA` (путь к файлу CA).

- [ ] **Step 1: Переписать `worker.py`**

Обязательные детали реализации:

- Только стандартная библиотека: `json`, `multiprocessing`, `os`, `socket`, `ssl`, `sys`, `threading`, `time`, `urllib.error`, `urllib.request`. Из `model.py` — только `count_hits`.
- Константы: `API_URL = os.getenv('API_URL', 'http://api:8000').rstrip('/')`, `TOKEN = os.getenv('WORKER_TOKEN', '')`, `WORKER = os.getenv('WORKER_ID') or socket.gethostname()`, `SLOTS = int(os.getenv('WORKER_SLOTS', '2'))`, `RENEW_EVERY = 1.0`, `POLL = 0.2`.
- `call(path, payload=None, method=None, timeout=30)`: `urllib.request.Request` с заголовками `Authorization: Bearer <TOKEN>` и `Content-Type: application/json`; `context=ssl.create_default_context(cafile=os.getenv('WORKER_CA'))` только если `WORKER_CA` задан; при статусе `204` вернуть `None`.
- Ошибка `401` или `403` при обращении к API печатается в лог с текстом «токен недействителен или отозван» и завершает процесс (`raise SystemExit(1)`), чтобы воркер не крутился вхолостую.
- `compute(pipe, points, seed)` — как сейчас: `pipe.send(count_hits(points, seed))`, `daemon=True`.
- Два потока: `claim_loop` (long-poll выдача, запуск дочернего процесса) и `supervisor_loop` (раз в 200 мс проверяет дочерние процессы, раз в секунду шлёт `renew`).
- Общее состояние воркеров — словарь `active` под `threading.Lock`: `attempt -> (part, process, pipe)`.
- `supervisor_loop`: если дочерний процесс умер — `complete` с `outcome='done'` и `hits` из трубы (при `exitcode == 0`), иначе `outcome='failed'` с `detail=f'exit {exitcode}'`; по `gone` из ответа `renew` дочерний процесс завершается (`terminate`).
- `register()` вызывается перед стартом потоков и повторяется с паузой в 1 с, пока API не ответит `200`.
- Healthcheck-режим: `sys.argv[1:] == ['health']` → `GET /work/status?worker=<WORKER>`; код возврата `0`, если `alive` истинно, иначе `1`.
- Если `TOKEN` пуст — `raise SystemExit('WORKER_TOKEN обязателен: попросите у администратора токен роли worker')`.

- [ ] **Step 2: Сузить образ воркера в `Dockerfile`**

Заменить стадию:

```dockerfile
FROM python:3.12-slim AS worker
WORKDIR /app
ENV PYTHONUNBUFFERED=1
# В образе воркера нет ни драйвера БД, ни HTTP-фреймворка: только расчёт и
# разговор с API по HTTP на стандартной библиотеке.
COPY model.py worker.py ./
USER nobody
CMD ["python","worker.py"]
```

- [ ] **Step 3: Развести окружение в `compose.yaml`**

Заменить общий `x-env` на два якоря:

```yaml
x-db-env: &db-env
  PGHOST: db
  PGDATABASE: cluster
  PGUSER: cluster
  PGPASSWORD: ${POSTGRES_PASSWORD:?Set a local password in .env}
  ADMIN_PASSWORD: ${ADMIN_PASSWORD:?Set ADMIN_PASSWORD in .env}
  WORKER_SLOTS: ${WORKER_SLOTS:-2}
x-worker-env: &worker-env
  API_URL: http://api:8000
  WORKER_TOKEN: ${WORKER_TOKEN:-}
  WORKER_ID: ${WORKER_ID:-}
  WORKER_SLOTS: ${WORKER_SLOTS:-2}
```

Сервис `api` получает `environment: *db-env`, сервис `worker` — `environment: *worker-env`. У сервиса `db` оставить только `POSTGRES_*`.

- [ ] **Step 4: Проверить, что образ воркера чист**

Run: `docker compose build worker` → `docker compose run --rm --no-deps worker python -c "import psycopg"`
Expected: FAIL — `ModuleNotFoundError: No module named 'psycopg'`

Run: `docker compose run --rm --no-deps worker python -c "import worker, model; print('ok')"`
Expected: PASS — печатает `ok`

- [ ] **Step 5: Проверить, что у воркера нет переменных базы**

Run: `docker compose run --rm --no-deps worker python -c "import os; print([k for k in os.environ if k.startswith('PG')])"`
Expected: `[]`

- [ ] **Step 6: Поднять стенд и убедиться, что воркеры работают через API**

Run: выпустить токен, положить его в `.env` как `WORKER_TOKEN=`, затем `docker compose up -d --build --wait` и `uv run python -m tests.smoke`
Expected: PASS — `PASS: health, deterministic result, worker death does not lose the job`

- [ ] **Step 7: Проверить отказ воркера: задачу должен пересчитать другой**

Run: `docker compose logs --no-color worker | Select-String 'worker='` (или `docker compose logs worker`)
Expected: в логах видны строки `worker=... job=... part=... attempt=...` — выдача идёт через API.

- [ ] **Step 8: Проверить поведение при пустом токене**

Run: `docker compose run --rm --no-deps -e WORKER_TOKEN= worker`
Expected: процесс завершается с сообщением `WORKER_TOKEN обязателен: ...` и ненулевым кодом возврата.

- [ ] **Step 9: Проверить поведение при отозванном или чужом токене**

Run: выпустить токен, отозвать его (`DELETE /auth/tokens/<id>` с `X-Admin-Password`), затем `docker compose run --rm --no-deps -e WORKER_TOKEN=<отозванный> worker`
Expected: процесс завершается с сообщением о недействительном или отозванном токене и ненулевым кодом возврата — а не крутится вхолостую.

- [ ] **Step 10: Закоммитить**

```bash
git add worker.py Dockerfile compose.yaml
git commit -m "Talk to the API over HTTP and drop the database from the worker image"
```

---

### Task 6: Холодный старт одной командой

**Files:**
- Create: `tools/bootstrap.py`
- Modify: `Justfile` (`set dotenv-load`, `up`, `token`, `auth`, `work`)
- Modify: `.env.example`

**Interfaces:**
- Consumes: `POST /auth/tokens` из задачи 3; `tools/demo.py` — помощники `client_token`, `admin_password` (тесты читают `.env` сами, поэтому дублирования нет).
- Produces: `python tools/bootstrap.py up` — полный холодный старт; `python tools/bootstrap.py token <имя> <роль>` — выпуск токена и печать секрета.

- [ ] **Step 1: Создать `tools/bootstrap.py`**

Обязательное поведение:

- `load_env_file() -> dict` — разбор `.env` в словарь `{'KEY': 'value'}`; строки с `#` и без `=` пропускаются.
- `set_env_value(text, key, value) -> str` — заменить строку `KEY=...` в тексте `.env` или дописать в конец; остальные строки и комментарии сохраняются.
- `ensure_env() -> dict` — если `.env` нет, создать его из `.env.example`; если `POSTGRES_PASSWORD` или `ADMIN_PASSWORD` пустые — сгенерировать (`secrets.token_urlsafe(24)`) и записать.
- `compose(*args) -> None` — `subprocess.run(['docker', 'compose', *args], check=True, cwd=ROOT)`: compose читает `.env` и `compose.yaml` из каталога проекта.
- `issue(base, admin, name, role) -> str` — `POST /auth/tokens`, вернуть `token`; при ошибке HTTP — текст ответа в исключение.
- `probe(base, token, kind) -> bool` — `GET /metrics` для клиентского токена и `GET /work/status?worker=bootstrap-probe` для рабочего: `True`, если ответ `200`.
- `ensure_tokens() -> None` — для `WORKER_TOKEN` (роль `worker`, имя `local-worker`) и `CLIENT_TOKEN` (роль `client`, имя `local-client`): если токена нет или он не проходит проверку — выпустить новый и записать в `.env`.
- `up()` — порядок: `ensure_env()` → `compose('up', '-d', '--wait', 'db', 'api')` → `ensure_tokens()` → `compose('up', '-d', '--build', '--wait')` → напечатать адрес API и токены (секреты не печатать, кроме выпущенного по запросу).
- `token(name, role)` — `ensure_env()` → `compose('up', '-d', '--wait', 'db', 'api')` → выпустить токен → напечатать его.
- Точка входа: `main()` разбирает `sys.argv`: `up` (по умолчанию) или `token <имя> [роль=worker]`.

- [ ] **Step 2: Обновить `.env.example`**

```
# Set a fresh local password before launch
POSTGRES_PASSWORD=
ADMIN_PASSWORD=
API_PORT=18763
WORKER_SLOTS=2
WORKER_CPUS=1
# Issued by `just up`; the worker needs the worker token, scripts need the client one.
WORKER_TOKEN=
CLIENT_TOKEN=
```

- [ ] **Step 3: Переписать рецепты `Justfile`**

Добавить первой строкой `set dotenv-load` (just 1.58 грузит `.env`, если он есть, и не падает, если его нет), заменить рецепт `up` и добавить новые:

```
# Холодный старт: .env, выпуск токенов, весь стенд.
up:
    uv run python tools/bootstrap.py up

# Токен для удалённой машины: `just token worker-nas`.
token name role="worker":
    uv run python tools/bootstrap.py token {{name}} {{role}}

# Аутентификация API: роли, администратор, ротация, отзыв.
auth:
    docker compose exec -T api python - < tests/auth_http.py

# Протокол воркера: регистрация, выдача, продление, завершение.
work:
    uv run python -m tests.work
```

- [ ] **Step 4: Проверить холодный старт с нуля**

Run: `docker compose down -v` → удалить `.env` → `just --shell cmd --shell-arg /c up`
Expected: `.env` создан, стенд поднялся, в `.env` появились `WORKER_TOKEN` и `CLIENT_TOKEN`; `docker compose ps` показывает `db`, `api` и три `worker` в состоянии healthy.

- [ ] **Step 5: Проверить идемпотентность**

Run: `just --shell cmd --shell-arg /c up` ещё раз
Expected: стенд остаётся рабочим, значения токенов в `.env` не изменились (повторный выпуск не происходит, пока токен проходит проверку).

- [ ] **Step 6: Проверить выпуск токена для удалённой машины**

Run: `just --shell cmd --shell-arg /c token worker-nas`
Expected: напечатан секрет вида `mc_...` (46 символов).

- [ ] **Step 7: Закоммитить**

```bash
git add tools/bootstrap.py Justfile .env.example
git commit -m "Bring the whole stand up with one command"
```

---

### Task 7: Caddy перед API — TLS для удалённых машин

**Files:**
- Create: `compose.edge.yaml`
- Create: `Caddyfile`
- Modify: `.env.example` (переменные `API_DOMAIN`, `TLS_MODE`, `EDGE_HTTPS_PORT`)

**Interfaces:**
- Consumes: сервис `api` из `compose.yaml`; переменные `API_DOMAIN`, `TLS_MODE`.
- Produces: оверлей `compose.edge.yaml` с сервисом `caddy`, публикующий `${EDGE_HTTPS_PORT:-8443}` и `${EDGE_HTTP_PORT:-8080}`; `Caddyfile` с `reverse_proxy api:8000` и `tls {$TLS_MODE}`.

- [ ] **Step 1: Создать `Caddyfile`**

```
# TLS терминирует Caddy, дальше — plain HTTP по внутренней сети Compose.
# API_DOMAIN — домен стенда; TLS_MODE — internal (свой CA) или пусто (публичный сертификат).
{$API_DOMAIN} {
	tls {$TLS_MODE}
	reverse_proxy api:8000
}
```

- [ ] **Step 2: Создать `compose.edge.yaml`**

```yaml
# Оверлей: TLS перед API. Основной compose.yaml без Caddy работает как раньше.
services:
  caddy:
    image: caddy:2-alpine
    depends_on: {api: {condition: service_healthy}}
    environment:
      API_DOMAIN: ${API_DOMAIN:-localhost}
      TLS_MODE: ${TLS_MODE:-internal}
    ports:
      - '${EDGE_HTTPS_PORT:-8443}:443'
      - '${EDGE_HTTP_PORT:-8080}:80'
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
      - caddy-config:/config
volumes:
  caddy-data:
  caddy-config:
```

- [ ] **Step 3: Дополнить `.env.example`**

```
# TLS-оверлей: домен стенда и режим сертификата (internal — свой CA).
API_DOMAIN=localhost
TLS_MODE=internal
EDGE_HTTPS_PORT=8443
EDGE_HTTP_PORT=8080
```

- [ ] **Step 4: Поднять оверлей и проверить TLS**

Run: `docker compose -f compose.yaml -f compose.edge.yaml up -d --wait`
Expected: сервис `caddy` в состоянии healthy.

Run: `curl -k -s -o NUL -w "%{http_code}" https://localhost:8443/health`
Expected: `200`

Run: `curl -k -s -o NUL -w "%{http_code}" https://localhost:8443/metrics`
Expected: `401` (TLS работает, но токен по-прежнему обязателен)

- [ ] **Step 5: Проверить, что с корневым CA Caddy цепочка доверенная**

Run: `docker compose -f compose.yaml -f compose.edge.yaml exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > caddy-root.crt`, затем `curl --cacert caddy-root.crt -s -o NUL -w "%{http_code}" https://localhost:8443/health`
Expected: `200` без `-k`

- [ ] **Step 6: Остановить оверлей**

Run: `docker compose -f compose.yaml -f compose.edge.yaml down`
Expected: основной стенд (`compose.yaml`) продолжает работать.

- [ ] **Step 7: Закоммитить**

```bash
git add compose.edge.yaml Caddyfile .env.example
git commit -m "Put TLS in front of the API with Caddy"
```

---

### Task 8: Конвейер CI

**Files:**
- Modify: `.github/workflows/ci.yml` (стадия `test / stack`; стадия `test / schema on postgres`)

**Interfaces:**
- Consumes: `tools/bootstrap.py up`, `just smoke`, `just auth`, `just work`, `just check-auth` из задач 2–6.
- Produces: зелёный конвейер на GitHub Actions.

- [ ] **Step 1: Переписать стадию `stack`**

Заменить шаг `start the stack`:

```yaml
      - name: start the stack
        run: uv run python tools/bootstrap.py up
```

Заменить шаг `smoke` и добавить шаги:

```yaml
      # Задача считается, части сходятся с пересчётом, убитый воркер задачу
      # не теряет.
      - run: just smoke
      # Протокол воркера: регистрация, выдача, продление, завершение, чужие попытки.
      - run: just work
      # Аутентификация: роли, администратор, ротация, отзыв, только хеш в базе.
      - run: just auth
```

- [ ] **Step 2: Добавить проверку токенов в стадию `migrations`**

После `- run: just check-migrations` добавить:

```yaml
      # Выпуск, ротация и отзыв токенов на настоящем Postgres.
      - run: just check-auth
```

- [ ] **Step 3: Прогнать конвейер локально**

Run: `just style`, `just type`, `just test`, затем `just check-migrations` и `just check-auth` (нужен Postgres; в CI — сервис конвейера).
Expected: все команды завершаются с кодом `0`.

- [ ] **Step 4: Закоммитить и отправить**

```bash
git add .github/workflows/ci.yml
git commit -m "Run the brokered stack and the token checks in CI"
git push
```

Ожидание: GitHub Actions — все стадии зелёные, образы `api` и `worker` опубликованы в GHCR.

---

### Task 9: Документация

**Files:**
- Modify: `README.md`
- Modify: `REPORT.md`

**Interfaces:**
- Consumes: готовый стенд и новый протокол из задач 1–8.
- Produces: инструкция, по которой стенд поднимается одной командой и по которой видна новая архитектура.

- [ ] **Step 1: Переписать раздел «Запуск с нуля» в `README.md`**

Содержание: `just up` вместо ручной последовательности; выдача токенов; примеры запросов с `Authorization: Bearer $CLIENT_TOKEN`; `just token worker-nas` для удалённой машины; `WORKER_ID` для машин с одинаковым именем хоста; описание `compose.edge.yaml` и `WORKER_CA`; оговорка, что повторный выпуск токена с тем же именем отзывает прежний.

- [ ] **Step 2: Обновить раздел «Схема и SQL»**

Добавить таблицу `tokens` в описание схемы и связь `workers.token_id → tokens.id`; показать, что воркер больше не ходит в базу.

- [ ] **Step 3: Обновить раздел «Почему очередь корректна»**

Пункт 2: recovery теперь у API, а не у воркера; fencing остаётся в базе. Пункт о lease: воркер продлевает аренду вызовом `/work/renew` раз в секунду.

- [ ] **Step 4: Обновить раздел «Проверки и защита»**

Добавить `just auth` и `just work` в перечень; добавить строку о том, что `tests/auth_http.py` выполняется внутри контейнера API.

- [ ] **Step 5: Обновить `REPORT.md`**

Раздел «Стенд и методика»: добавить, что воркер общается с API по HTTP, а API — единственный клиент базы; упомянуть схему аутентификации (выпуск токена администратором, в базе только SHA-256) и Caddy перед API.

Раздел «Проверки для защиты»: добавить строку в таблице требований — «Разграничение доступа: выпуск, ротация и отзыв токена; в базе только хеш» со ссылкой на `tests/auth_http.py` и `evidence/auth.txt`.

Раздел «Журнал использования ИИ»: добавить стрку о переводе воркера на API (решение, проверка, что поменялось в измерениях).

- [ ] **Step 6: Закоммитить**

```bash
git add README.md REPORT.md
git commit -m "Describe the broker architecture, the tokens and the TLS edge"
```

---

### Task 10: Пересборка измерений

**Files:**
- Modify: `evidence/*.json`, `evidence/*.txt`, `evidence/*.md`, `evidence/benchmark.svg` (перезаписываются сценариями)
- Modify: `REPORT.md` (числовой раздел берётся из `evidence/results.md`)

**Interfaces:**
- Consumes: готовый стенд из задач 1–9; сценарии `tests/demo.py`, `tests/benchmark.py`, `tests/results.py`, `tests/database.py`, `tests/persistence.py`, `tests/fencing.py`, `tests/capacity.sql`, `tests/fairness.sql`.
- Produces: `evidence/`, согласованный с новой архитектурой, и числа в `REPORT.md`.

- [ ] **Step 1: Пересобрать сценарий отказа**

Run: `uv run python -m tests.demo`
Expected: PASS — `PASS: invalid input, failover, deterministic aggregation, cancellation, priority`

- [ ] **Step 2: Пересобрать протокол измерений**

Run: `uv run python -m tests.results`
Expected: обновлённый `evidence/results.md` без ошибок.

- [ ] **Step 3: Пересобрать benchmark**

Run: `uv run python -m tests.benchmark`
Expected: `evidence/benchmark.json` и `evidence/benchmark.svg` перезаписаны; во всех конфигурациях одинаковое число попаданий; в конце возвращены три воркера (`docker compose ps` показывает `worker` × 3).

- [ ] **Step 4: Пересобрать fencing, ёмкость и разграничение доступа**

Run: `docker compose exec -T api python - < tests/fencing.py > evidence/fencing.txt`
Run: `docker compose exec -T db psql -U cluster -d cluster -f tests/capacity.sql > evidence/capacity.txt`
Run: `docker compose exec -T db psql -v ON_ERROR_STOP=1 -U cluster -d cluster -f tests/fairness.sql`
Run: `docker compose exec -T api python - < tests/auth_http.py > evidence/auth.txt`
Expected: `PASS` в выводе fencing и auth; в `capacity.txt` у каждого воркера `within_capacity = t`.

- [ ] **Step 5: Пересобрать восстановление и сохранность**

Run: `uv run python -m tests.database`
Run: `uv run python -m tests.persistence`
Expected: `PASS: independent restore and 100000-job plans` и `PASS: identical job and result after down/up`.

- [ ] **Step 6: Проверить полный набор проверок**

Run: `just style`, `just type`, `just test`, `just check-migrations`, `just check-auth`, `just smoke`, `just work`, `just auth`
Expected: все команды завершаются с кодом `0`.

- [ ] **Step 7: Внести числа в `REPORT.md`**

Взять новые значения из `evidence/results.md` (медианы времени, CPU-секунды, число попаданий, время плана) и заменить старые в числовом разделе `REPORT.md`. Не переносить в отчёт ни одного числа из прежних измерений.

- [ ] **Step 8: Закоммитить и отправить**

```bash
git add evidence REPORT.md
git commit -m "Re-measure the stand on the brokered architecture"
git push
```

Ожидание: GitHub Actions зелёные, `evidence/` соответствует новой архитектуре.

---

## Порядок и зависимости

```
Task 1 (схема) → Task 2 (auth.py) → Task 3 (аутентификация API) → Task 4 (/work/*)
    → Task 5 (воркер и образ) → Task 6 (just up) → Task 7 (Caddy) → Task 8 (CI)
    → Task 9 (документация) → Task 10 (измерения)
```

Задачи 1–5 оставляют стенд рабочим на каждом шаге: после задачи 3 клиентские сценарии требуют токен, после задачи 4 появляется протокол воркера, после задачи 5 воркер перестаёт ходить в базу. Задачи 7, 9 и 10 не меняют код стенда.

## Что не входит в план

- Горизонтальное масштабирование API (несколько копий) не проверяется; механизм long-poll переживает его за счёт перепроверки раз в 200 мс.
- Репликация Postgres, HA, мониторинг, Grafana, веб-интерфейс — вне области.
