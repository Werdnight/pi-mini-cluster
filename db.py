import os
from pathlib import Path
import psycopg
from psycopg.rows import dict_row

SQL = Path(__file__).parent / 'sql'
CAPACITY = int(os.getenv('WORKER_SLOTS', '2'))
if not 1 <= CAPACITY <= 32:
    raise ValueError('WORKER_SLOTS must be 1..32')


def connect():
    return psycopg.connect(row_factory=dict_row, connect_timeout=3)


def migrate():
    with connect() as db:
        db.execute('SELECT pg_advisory_xact_lock(947123)')
        db.execute('CREATE TABLE IF NOT EXISTS migrations(name text PRIMARY KEY)')
        for path in sorted(SQL.glob('[0-9]*.sql')):
            if db.execute('SELECT name FROM migrations WHERE name=%s', (path.name,)).fetchone() is None:
                db.execute(path.read_text())
                db.execute('INSERT INTO migrations VALUES(%s)', (path.name,))
