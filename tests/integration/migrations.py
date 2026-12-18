"""Схема на настоящем Postgres: миграции применяются и держат ограничения.

Запускается против пустой базы (в CI — сервис конвейера). Проверяет, что
файлы `mini_cluster/sql/migrations/` образуют схему целиком, что ограничения действительно отклоняют
то, что не должно попасть в базу, и что повторное применение миграций ничего
не ломает.
"""

from typing import Any, TypedDict

import psycopg

from mini_cluster import db
from mini_cluster.db import DbConnection


class NameRow(TypedDict):
    name: str


class TableRow(TypedDict):
    t: bool


class IdRow(TypedDict):
    id: int


class CountRow(TypedDict):
    n: int


def rejects(conn: DbConnection, statement: str, params: Any = None) -> str | None:
    """Запрос обязан быть отклонён; возвращает класс ошибки или None."""
    try:
        with conn.transaction():
            conn.execute(db.sql(statement), params)
    except psycopg.Error as exc:
        return type(exc).__name__
    return None


def expect(conn: DbConnection, wanted: str, statement: str, params: Any = None) -> None:
    """Ограничение должно отклонить запрос именно так."""
    got = rejects(conn, statement, params)
    assert got == wanted, f'{statement} -> {got}, ожидалось {wanted}'


def main() -> None:
    db.migrate()
    with db.connect() as conn:
        applied = [r['name'] for r in conn.execute(db.sql('SELECT name FROM migrations ORDER BY name')).fetchall()]
        files = sorted(p.name for p in db.MIGRATIONS.glob('[0-9]*.sql'))
        assert applied == files, f'применены {applied}, ожидались {files}'

        # Повторное применение: применённые файлы не применяются заново.
        db.migrate()
        again = [r['name'] for r in conn.execute(db.sql('SELECT name FROM migrations ORDER BY name')).fetchall()]
        assert again == files, f'повторное применение изменило список: {again}'

        for table in ('jobs', 'parts', 'attempts', 'workers', 'tokens'):
            row: TableRow = db.one(conn, 'SELECT to_regclass(%s) IS NOT NULL AS t', (table,))
            assert row['t'], f'нет таблицы {table}'

        # У воркера появляется ссылка на выпустивший его токен.
        column: CountRow = db.one(
            conn,
            "SELECT count(*) n FROM information_schema.columns WHERE table_name='workers' AND column_name='token_id'",
        )
        assert column['n'] == 1, 'нет колонки workers.token_id'

        # Резерв воркера считается на горячем пути — нужен индекс.
        index: CountRow = db.one(
            conn,
            "SELECT count(*) n FROM pg_indexes WHERE tablename='attempts' AND indexname='active_attempts_worker'",
        )
        assert index['n'] == 1, 'нет индекса active_attempts_worker'

        # Роль токена ограничена двумя значениями.
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO tokens(name,role,token_hash) VALUES('bad-role','admin',decode('00','hex'))",
        )
        # Один хеш — один токен. Пробные строки от прошлых прогонов убираем,
        # иначе проверка зависела бы от того, как часто запускали сценарий.
        conn.execute(db.sql("DELETE FROM tokens WHERE name IN ('probe','probe-2')"))
        conn.execute(db.sql("INSERT INTO tokens(name,role,token_hash) VALUES('probe','worker',decode('00','hex'))"))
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

        # CHECK-ограничения jobs: точки, приоритет, состояние, попадание в круг.
        expect(
            conn, 'CheckViolation', 'INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key) VALUES(-1,1,1,0,1,0)'
        )
        expect(
            conn, 'CheckViolation', 'INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key) VALUES(10,1,1,42,1,0)'
        )
        expect(
            conn, 'CheckViolation', 'INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key) VALUES(10,1,1,0,0,0)'
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key,state) VALUES(10,1,1,0,1,0,'bogus')",
        )
        # Состояние и число попаданий связаны: «готово» без числа — нельзя.
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key,state) VALUES(10,1,1,0,1,0,'done')",
        )
        expect(
            conn,
            'CheckViolation',
            'INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key,hits) VALUES(10,1,1,0,1,0,99)',
        )

        # Рабочая строка: без неё проверки ниже не имеют смысла.
        job_row: IdRow = db.one(
            conn,
            'INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key) VALUES(10,1,10,0,1,0) RETURNING id',
        )
        job = job_row['id']
        part_row: IdRow = db.one(
            conn, 'INSERT INTO parts(job,ordinal,points,seed) VALUES(%s,0,10,1) RETURNING id', (job,)
        )
        part = part_row['id']
        conn.execute(db.sql("INSERT INTO workers(id,capacity) VALUES('ci-worker',1) ON CONFLICT(id) DO NOTHING"))
        # Ссылка воркера на несуществующий токен — нельзя.
        expect(conn, 'ForeignKeyViolation', "UPDATE workers SET token_id=999999 WHERE id='ci-worker'")

        # Попытка с номером повторяется — уникальный индекс.
        conn.execute(
            db.sql(
                "INSERT INTO attempts(part,worker,slots,number,expires) VALUES(%s,'ci-worker',1,1,now()+interval '1 minute')"
            ),
            (part,),
        )
        expect(
            conn,
            'UniqueViolation',
            "INSERT INTO attempts(part,worker,slots,number,expires) VALUES(%s,'ci-worker',1,1,now()+interval '1 minute')",
            (part,),
        )
        # Две активные попытки одной части — нельзя: это и есть fencing.
        expect(
            conn,
            'UniqueViolation',
            "INSERT INTO attempts(part,worker,slots,number,expires) VALUES(%s,'ci-worker',1,2,now()+interval '1 minute')",
            (part,),
        )
        # Номер попытки больше трёх — нельзя.
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO attempts(part,worker,slots,number,expires) VALUES(%s,'ci-worker',1,4,now()+interval '1 minute')",
            (part,),
        )
        # Часть не может принадлежать несуществующей задаче.
        expect(
            conn,
            'ForeignKeyViolation',
            "INSERT INTO attempts(part,worker,slots,number,expires) VALUES(999999,'ci-worker',1,1,now()+interval '1 minute')",
        )

        # Проверки не оставляют следов в живой базе: активная попытка
        # на части со состоянием `queued` сбивала бы воркеров с
        # `UniqueViolation`. Всё, что выше, откатывается.
        conn.rollback()

    print('PASS: migrations apply once, constraints hold, repeat apply is a no-op')


if __name__ == '__main__':
    main()
