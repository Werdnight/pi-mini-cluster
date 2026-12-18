"""Схема на настоящем Postgres: миграции применяются и держат ограничения.

Запускается против пустой базы (в CI — сервис конвейера). Проверяет, что
файлы `mini_cluster/sql/migrations/` образуют схему целиком, что ограничения действительно отклоняют
то, что не должно попасть в базу, что повторное применение миграций ничего
не ломает, и что 003 переносит старые данные.
"""

from typing import Any, TypedDict

import psycopg

from mini_cluster import db
from mini_cluster.db import DbConnection
from mini_cluster.tasks.monte_carlo import pi_string


class TableRow(TypedDict):
    t: bool


class IdRow(TypedDict):
    id: int


class TasksRow(TypedDict):
    tasks: list[str]


class MigratedJobRow(TypedDict):
    task: str
    params: dict[str, Any]
    result: dict[str, Any] | None
    state: str


class MigratedPartRow(TypedDict):
    kind: str
    payload: dict[str, Any]
    result: dict[str, Any] | None
    state: str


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


def check_backfill(conn: DbConnection) -> None:
    conn.execute(db.sql('CREATE SCHEMA migration_backfill_test'))
    conn.execute(db.sql('SET search_path TO migration_backfill_test'))
    try:
        conn.execute(db.sql((db.MIGRATIONS / '001_schema.sql').read_text(encoding='utf-8')))
        conn.execute(db.sql((db.MIGRATIONS / '002_queue_index.sql').read_text(encoding='utf-8')))
        old_job: IdRow = db.one(
            conn,
            """INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key,state,hits)
            VALUES(100,42,100,0,1,0,'done',78) RETURNING id""",
        )
        old_part: IdRow = db.one(
            conn,
            """INSERT INTO parts(job,ordinal,points,seed,state,hits)
            VALUES(%s,0,100,42,'done',78) RETURNING id""",
            (old_job['id'],),
        )
        conn.execute(
            db.sql("INSERT INTO workers(id,capacity) VALUES('old-worker',2)"),
        )
        old_attempt: IdRow = db.one(
            conn,
            """INSERT INTO attempts(part,worker,slots,number,started,expires,ended,outcome)
            VALUES(%s,'old-worker',1,1,now(),now()+interval '1 minute',now(),'done') RETURNING id""",
            (old_part['id'],),
        )
        conn.execute(db.sql((db.MIGRATIONS / '003_generic_tasks.sql').read_text(encoding='utf-8')))

        job: MigratedJobRow = db.one(
            conn,
            'SELECT task,params,result,state FROM jobs WHERE id=%s',
            (old_job['id'],),
        )
        assert job['task'] == 'monte_carlo@1'
        assert job['params'] == {'points': 100, 'seed': 42, 'chunk': 100}
        assert job['state'] == 'done'
        assert job['result'] == {'hits': 78, 'pi': pi_string(78, 100)}
        part: MigratedPartRow = db.one(
            conn,
            'SELECT kind,payload,result,state FROM parts WHERE id=%s',
            (old_part['id'],),
        )
        assert part == {
            'kind': 'part',
            'payload': {'points': 100, 'seed': 42},
            'result': {'hits': 78},
            'state': 'done',
        }
        finalize: MigratedPartRow = db.one(
            conn,
            "SELECT kind,payload,result,state FROM parts WHERE job=%s AND kind='finalize'",
            (old_job['id'],),
        )
        assert finalize['state'] == 'done' and finalize['result'] == job['result']
        attempt: IdRow = db.one(conn, 'SELECT id FROM attempts WHERE id=%s', (old_attempt['id'],))
        assert attempt['id'] == old_attempt['id']
    finally:
        conn.execute(db.sql('SET search_path TO public'))
        conn.execute(db.sql('DROP SCHEMA migration_backfill_test CASCADE'))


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

        for table in ('jobs', 'parts', 'attempts', 'workers'):
            row: TableRow = db.one(conn, 'SELECT to_regclass(%s) IS NOT NULL AS t', (table,))
            assert row['t'], f'нет таблицы {table}'

        # CHECK-ограничения jobs.
        expect(
            conn,
            'NotNullViolation',
            "INSERT INTO jobs(params,priority,slots,rank_key) VALUES('{}'::jsonb,0,1,0)",
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(task,params,priority,slots,rank_key) VALUES('monte_carlo@1','[]'::jsonb,0,1,0)",
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(task,params,priority,slots,rank_key) VALUES('monte_carlo@1','{}'::jsonb,42,1,0)",
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(task,params,priority,slots,rank_key) VALUES('monte_carlo@1','{}'::jsonb,0,0,0)",
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(task,params,priority,slots,rank_key,state) VALUES('monte_carlo@1','{}'::jsonb,0,1,0,'bogus')",
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(task,params,priority,slots,rank_key,state) VALUES('monte_carlo@1','{}'::jsonb,0,1,0,'done')",
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO jobs(task,params,priority,slots,rank_key,state,result) VALUES('monte_carlo@1','{}'::jsonb,0,1,0,'failed','{\"hits\":1}'::jsonb)",
        )

        job_row: IdRow = db.one(
            conn,
            """INSERT INTO jobs(task,params,priority,slots,rank_key)
            VALUES('monte_carlo@1','{"points":10,"seed":1,"chunk":10}'::jsonb,0,1,0) RETURNING id""",
        )
        job = job_row['id']
        part_row: IdRow = db.one(
            conn,
            """INSERT INTO parts(job,ordinal,kind,payload)
            VALUES(%s,0,'part','{"points":10,"seed":1}'::jsonb) RETURNING id""",
            (job,),
        )
        part = part_row['id']
        conn.execute(db.sql("INSERT INTO workers(id,capacity) VALUES('ci-worker',1) ON CONFLICT(id) DO NOTHING"))
        worker_tasks: TasksRow = db.one(conn, "SELECT tasks FROM workers WHERE id='ci-worker'")
        assert worker_tasks['tasks'] == []

        # Ограничения parts и finalize-шага.
        expect(
            conn,
            'CheckViolation',
            """INSERT INTO parts(job,ordinal,kind,payload,state)
            VALUES(%s,1,'part','{}'::jsonb,'blocked')""",
            (job,),
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO parts(job,ordinal,kind,payload) VALUES(%s,1,'other','{}'::jsonb)",
            (job,),
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO parts(job,ordinal,kind,payload) VALUES(%s,1,'part','[]'::jsonb)",
            (job,),
        )
        expect(
            conn,
            'CheckViolation',
            "INSERT INTO parts(job,ordinal,kind,payload,state) VALUES(%s,1,'part','{}'::jsonb,'done')",
            (job,),
        )
        conn.execute(
            db.sql(
                """INSERT INTO parts(job,ordinal,kind,payload,state)
                VALUES(%s,1,'finalize','{}'::jsonb,'blocked')"""
            ),
            (job,),
        )
        expect(
            conn,
            'UniqueViolation',
            """INSERT INTO parts(job,ordinal,kind,payload,state)
            VALUES(%s,2,'finalize','{}'::jsonb,'blocked')""",
            (job,),
        )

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
        check_backfill(conn)

    print('PASS: migrations apply once, constraints hold, repeat apply is a no-op, backfill works')


if __name__ == '__main__':
    main()
