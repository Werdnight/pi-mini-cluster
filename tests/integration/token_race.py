"""Гонка за имя токена: второй запрос получает 409, а не 500.

Сценарий проверяет редкий путь: имя токена занимает другой запрос между
чтением строки и вставкой новой. Настоящая гонка трудно поймать, поэтому
вставка конкурента подставляется прямо перед вставкой токена. Ожидаемый
ответ — 409: имя занято, выпустите токен с другим именем.

Запускается внутри контейнера API: у базы стенда нет опубликованного
порта.
"""

import secrets
from typing import Any, cast

from mini_cluster import auth
from mini_cluster.auth import AlreadyExists, RoleConflict
from mini_cluster.db import DbConnection


def main() -> None:
    # Имя каждый раз новое: иначе сценарий попадёт в готовую строку и
    # проверит ротацию вместо гонки.
    name = f'race-probe-{secrets.token_hex(4)}'
    real_one = auth.one

    def one_with_competitor[T](db: DbConnection, query: str, params: Any = None) -> T:
        if 'INSERT INTO tokens' in query:
            # Другой запрос успел занять имя: вставляем конкурента.
            with auth.connect() as other:
                other.execute(
                    'INSERT INTO tokens(name,role,token_hash) VALUES(%s,%s,%s)',
                    (params[0], params[1], b'\x00' * 32),
                )
        return real_one(db, query, params)

    # Подмена видна только изнутри пакета: сценарий проверяет путь гонки.
    auth.one = cast(Any, one_with_competitor)
    try:
        auth.issue(name, 'client')
    except AlreadyExists:
        print('PASS: the name was taken, the request answers 409', flush=True)
    except RoleConflict:
        raise AssertionError('не тот исход: имя занято другой ролью') from None
    else:
        raise AssertionError('гонка не замечена: вставка прошла без конфликта')
    finally:
        with auth.connect() as db:
            db.execute('DELETE FROM tokens WHERE name=%s', (name,))


if __name__ == '__main__':
    main()
