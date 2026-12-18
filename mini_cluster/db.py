import os
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
from psycopg.rows import dict_row

SQL = Path(__file__).parent / 'sql'
MIGRATIONS = SQL / 'migrations'
QUERIES = SQL / 'queries'
CAPACITY = int(os.getenv('WORKER_SLOTS', '2'))
if not 1 <= CAPACITY <= 32:
    raise ValueError('WORKER_SLOTS must be 1..32')
# Предел ёмкости воркера: сколько слотов сервер готов отдать одному воркеру.
# Больше воркер не получит, сколько бы он ни объявил при регистрации.
MAX_SLOTS = int(os.getenv('MAX_WORKER_SLOTS', '32'))
if not 1 <= MAX_SLOTS <= 256:
    raise ValueError('MAX_WORKER_SLOTS must be 1..256')

type DbConnection = psycopg.Connection[dict[str, Any]]


def sql(text: str) -> LiteralString:
    """Текст запроса, прочитанный из файла.

    psycopg помечает параметр запроса как `LiteralString`: так проверяющий
    инструмент видит, что в SQL не подставляется строка извне. Наши файлы
    лежат в каталоге `mini_cluster/sql/` рядом с кодом, а значения передаются параметрами
    (`%s`), поэтому тип «литерала» снимается приведением.
    """
    return cast(LiteralString, text)


def connect() -> DbConnection:
    # Строки приходят словами: дальше по коду обращение идёт по именам колонок.
    # Параметр типа указан явно: иначе выводится Connection[tuple], и словари
    # в коде выглядят как ошибки типов.
    return psycopg.Connection[dict[str, Any]].connect(row_factory=dict_row, connect_timeout=3)


def one[T](db: DbConnection, query: str, params: Any = None) -> T:
    """Единственная строка результата.

    Пустой результат в местах, где строка обязана быть, — это ошибка запроса,
    а не пустое состояние: она поднимается здесь, чтобы вызывающий код не
    разбирал случай «строка есть или нет». Тип строки задаёт вызывающий код:
    словари psycopg не несут объявленных ключей.
    """
    row = db.execute(sql(query), params).fetchone()
    if row is None:
        raise LookupError('запрос не вернул ни одной строки')
    return cast(T, row)


def migrate() -> None:
    with connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(947123)')
        db.execute('CREATE TABLE IF NOT EXISTS migrations(name text PRIMARY KEY)')
        for path in sorted(MIGRATIONS.glob('[0-9]*.sql')):
            if db.execute('SELECT name FROM migrations WHERE name=%s', (path.name,)).fetchone() is None:
                db.execute(sql(path.read_text(encoding='utf-8')))
                db.execute('INSERT INTO migrations VALUES(%s)', (path.name,))
