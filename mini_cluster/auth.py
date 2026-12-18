"""Выпуск, проверка и отзыв токенов доступа.

Сам секрет нигде не хранится, кроме `.env` и выдачи при выпуске: в базе
лежит только его SHA-256.
"""

import base64
import hashlib
import hmac
import os
import secrets
from typing import Any

from psycopg.errors import UniqueViolation

from mini_cluster.db import connect, one
from mini_cluster.types import TokenRow

TOKEN_PREFIX = 'mc_'
TOKEN_BYTES = 32
ROLES = ('worker', 'client')


class RoleConflict(Exception):
    """Токен с таким именем уже есть, но с другой ролью."""


class AlreadyExists(Exception):
    """Токен с таким именем выпустил другой запрос: гонка за имя."""


def make_token() -> str:
    """Новый секрет: префикс и 43 символа base64url из 32 случайных байт."""
    raw = base64.urlsafe_b64encode(secrets.token_bytes(TOKEN_BYTES)).decode().rstrip('=')
    return TOKEN_PREFIX + raw


def token_hash(token: str) -> bytes:
    """Хеш секрета: в базе хранится только он."""
    return hashlib.sha256(token.encode()).digest()


def admin_ok(password: str) -> bool:
    """Пароль администратора из окружения; сравнение постоянного времени."""
    expected = os.getenv('ADMIN_PASSWORD', '')
    if not expected:
        return False
    return hmac.compare_digest(password, expected)


def issue(name: str, role: str) -> dict[str, Any]:
    """Выпустить токен и вернуть его вместе с записью.

    Повторный выпуск с тем же именем и той же ролью — ротация: прежний
    секрет перестаёт работать, выдаётся новый. Имя у токена единственное,
    поэтому ротация обновляет строку на месте. С другой ролью — конфликт:
    молча отозвать чужой токен нельзя, имя остаётся за его ролью.
    """
    if role not in ROLES:
        raise ValueError(f'роль должна быть одной из {ROLES}')
    token = make_token()
    with connect() as db:
        old = db.execute('SELECT id,role FROM tokens WHERE name=%s FOR UPDATE', (name,)).fetchone()
        if old and old['role'] != role:
            raise RoleConflict(name)
        if old:
            row: TokenRow = one(
                db,
                'UPDATE tokens SET token_hash=%s,created=clock_timestamp(),revoked=NULL WHERE id=%s RETURNING id,name,role',
                (token_hash(token), old['id']),
            )
        else:
            try:
                row = one(
                    db,
                    'INSERT INTO tokens(name,role,token_hash) VALUES(%s,%s,%s) RETURNING id,name,role',
                    (name, role, token_hash(token)),
                )
            except UniqueViolation:
                # Имя занято: пока строка читалась, её занял другой запрос.
                db.rollback()
                raise AlreadyExists(name) from None
    return dict(row, token=token)


def verify(token: str) -> dict[str, Any] | None:
    """Действительный токен — его запись; иначе None."""
    if not token:
        return None
    with connect() as db:
        row = db.execute(
            'SELECT id,name,role FROM tokens WHERE token_hash=%s AND revoked IS NULL',
            (token_hash(token),),
        ).fetchone()
    return dict(row) if row else None


def revoke(token_id: int) -> str:
    """Отозвать токен.

    Возвращает, что вышло: `revoked` — токен отозван, `already` — он был
    отозван раньше, `missing` — такого токена нет. Отзыв идемпотентен:
    повторный отзыв не должен выглядеть как ошибка.
    """
    with connect() as db:
        row = db.execute('SELECT id,revoked FROM tokens WHERE id=%s', (token_id,)).fetchone()
        if row is None:
            return 'missing'
        if row['revoked'] is not None:
            return 'already'
        db.execute('UPDATE tokens SET revoked=clock_timestamp() WHERE id=%s', (token_id,))
    return 'revoked'


def list_tokens() -> list[dict[str, Any]]:
    """Все токены без хешей и без секретов."""
    with connect() as db:
        rows = db.execute('SELECT id,name,role,created,revoked FROM tokens ORDER BY id').fetchall()
    return [dict(row) for row in rows]
