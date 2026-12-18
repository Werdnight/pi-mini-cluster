"""Выпуск, ротация и отзыв токенов на настоящей базе.

Запускается там, где доступна база: внутри контейнера API или в среде
конвейера с опубликованным Postgres.
"""

from mini_cluster import auth, db


def main():
    issued = auth.issue('probe-worker', 'worker')
    assert issued['token'].startswith('mc_')
    found = auth.verify(issued['token'])
    assert found and found['name'] == 'probe-worker' and found['role'] == 'worker'

    # Чужой секрет не подходит.
    assert auth.verify(issued['token'] + 'x') is None

    # Повторный выпуск с тем же именем и ролью — ротация: секрет новый, старый мёртв.
    again = auth.issue('probe-worker', 'worker')
    assert again['token'] != issued['token']
    assert auth.verify(issued['token']) is None
    revived = auth.verify(again['token'])
    assert revived and revived['id'] == again['id']

    # То же имя с другой ролью — конфликт, а не ротация.
    try:
        auth.issue('probe-worker', 'client')
        raise AssertionError('конфликт ролей не замечен')
    except auth.RoleConflict:
        pass

    # Неизвестная роль отвергается.
    try:
        auth.issue('probe-admin', 'admin')
        raise AssertionError('неизвестная роль принята')
    except ValueError:
        pass

    # Отзыв.
    assert auth.revoke(again['id']) == 'revoked'
    assert auth.verify(again['token']) is None
    # Повторный отзыв — тоже успех: отзыв идемпотентен.
    assert auth.revoke(again['id']) == 'already'
    # Несуществующий токен — «нет такого».
    assert auth.revoke(999999) == 'missing'

    # В базе лежит только хеш.
    with db.connect() as conn:
        row = db.one(conn, 'SELECT token_hash FROM tokens WHERE name=%s', ('probe-worker',))
        assert row['token_hash'] == auth.token_hash(again['token'])
        rows = conn.execute('SELECT * FROM tokens WHERE name=%s', ('probe-worker',)).fetchall()
        assert rows
        for r in rows:
            assert issued['token'] not in str(list(r.values()))
            assert again['token'] not in str(list(r.values()))

    # В списке токенов нет хешей и секретов.
    listed = auth.list_tokens()
    assert any(t['name'] == 'probe-worker' for t in listed)
    for t in listed:
        assert 'token_hash' not in t and 'token' not in t

    print('PASS: issued, rotated, role conflict, revoked, only the hash is stored')


if __name__ == '__main__':
    main()
