"""Аутентификация API: роли, администратор, ротация, отзыв, только хеш в базе.

Запускается внутри контейнера API: там есть пароль администратора в
окружении, доступ к базе и к самому API на localhost.
"""

import json
import os
import urllib.error
import urllib.request

from mini_cluster import db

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
