import os
from pathlib import Path
from typing import Any, LiteralString, cast

import psycopg
from psycopg.rows import dict_row

SQL = Path(__file__).parent / 'sql'
CAPACITY = int(os.getenv('WORKER_SLOTS', '2'))
if not 1 <= CAPACITY <= 32:
    raise ValueError('WORKER_SLOTS must be 1..32')


def sql(text: str) -> LiteralString:
    """Текст запроса, прочитанный из файла.

    psycopg помечает параметр запроса как `LiteralString`: так проверяющий
    инструмент видит, что в SQL не подставляется строка извне. Наши файлы
    лежат в каталоге `sql/` рядом с кодом, а значения передаются параметрами
    (`%s`), поэтому тип «литерала» снимается приведением.
    """
    return cast(LiteralString, text)


def connect() -> psycopg.Connection[dict[str, Any]]:
    # Строки приходят словами: дальше по коду обращение идёт по именам колонок.
    # Параметр типа указан явно: иначе выводится Connection[tuple], и словари
    # в коде выглядят как ошибки типов.
    return psycopg.Connection[dict[str, Any]].connect(row_factory=dict_row, connect_timeout=3)


def one(db: psycopg.Connection[dict[str, Any]], query: str, params: Any = None) -> dict[str, Any]:
    """Единственная строка результата.

    Пустой результат в местах, где строка обязана быть, — это ошибка запроса,
    а не пустое состояние: она поднимается здесь, чтобы вызывающий код не
    разбирал случай «строка есть или нет».
    """
    row = db.execute(sql(query), params).fetchone()
    if row is None:
        raise LookupError('запрос не вернул ни одной строки')
    return row


def migrate():
    with connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(947123)')
        db.execute('CREATE TABLE IF NOT EXISTS migrations(name text PRIMARY KEY)')
        for path in sorted(SQL.glob('[0-9]*.sql')):
            if db.execute('SELECT name FROM migrations WHERE name=%s', (path.name,)).fetchone() is None:
                db.execute(sql(path.read_text()))
                db.execute('INSERT INTO migrations VALUES(%s)', (path.name,))
