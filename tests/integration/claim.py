"""Взятие части: часть с активной попыткой не берётся второй раз.

Раньше воркер выбирал первую часть со состоянием `queued` и падал с
`UniqueViolation`, если у части уже была активная попытка: такие строки
появляются после сбоя, когда состояние части не успели обновить. Теперь
такая часть просто пропускается, а воркер продолжает работать.

Проверка идёт по правилам выбора, а не через живой кластер: воркеры
работают с той же базой и могут забрать тестовую задачу раньше проверки.

Сценарий выполняется внутри контейнера API: у базы нет опубликованного
порта. Все данные откатываются.
"""

from typing import Any

from mini_cluster.db import DbConnection, connect, one, sql
from mini_cluster.scheduler import CLAIM, pick_part

WORKER = 'claim-test'


def fixture(db: DbConnection, rank_key: float = -1e12) -> tuple[int, int, int]:
    """Задача с двумя частями; на первой висит активная попытка."""
    job_row: dict[str, Any] = one(
        db,
        """INSERT INTO jobs(points,chunk,slots,seed,priority,rank_key,state)
        VALUES(20,10,1,1,0,%s,'running') RETURNING id""",
        (rank_key,),
    )
    job = job_row['id']
    stale_row: dict[str, Any] = one(
        db,
        "INSERT INTO parts(job,ordinal,points,seed,state) VALUES(%s,0,10,1,'queued') RETURNING id",
        (job,),
    )
    stale = stale_row['id']
    fresh_row: dict[str, Any] = one(
        db,
        "INSERT INTO parts(job,ordinal,points,seed,state) VALUES(%s,1,10,1,'queued') RETURNING id",
        (job,),
    )
    fresh = fresh_row['id']
    db.execute(
        """INSERT INTO attempts(part,worker,slots,number,expires)
        VALUES(%s,%s,1,1,clock_timestamp()+interval '1 minute')""",
        (stale, WORKER),
    )
    return job, stale, fresh


def main() -> None:
    with connect() as db:
        db.execute(
            'INSERT INTO workers(id,capacity) VALUES(%s,2) ON CONFLICT(id) DO UPDATE SET capacity=2',
            (WORKER,),
        )
        job, stale, fresh = fixture(db)

        # Часть с активной попыткой не берётся, даже если состояние `queued`.
        chosen = pick_part(db, job)
        assert chosen is not None and chosen['id'] == fresh, chosen

        # Если все части заняты, свободных нет — это пусто, а не ошибка.
        db.execute(
            """INSERT INTO attempts(part,worker,slots,number,expires)
            VALUES(%s,%s,1,2,clock_timestamp()+interval '1 minute')""",
            (fresh, WORKER),
        )
        assert pick_part(db, job) is None

        # Задача, у которой все части заняты, не выбирается вовсе: воркер
        # не должен залипать на ней вместо другой работы.
        db.execute("UPDATE parts SET state='queued' WHERE job=%s", (job,))
        row = db.execute(sql(CLAIM), (1,)).fetchone()
        assert row is None or row['id'] != job, row

        db.rollback()

    print('PASS: a busy part is skipped and a busy job is not chosen')


if __name__ == '__main__':
    main()
