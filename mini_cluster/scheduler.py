from typing import cast

from mini_cluster.db import CAPACITY, QUERIES, DbConnection, connect, one, sql
from mini_cluster.model import partition, validate
from mini_cluster.types import (
    AttemptOutcome,
    CapacityRow,
    ClaimedJob,
    IdRow,
    JobParams,
    JobState,
    JobStateRow,
    PartRef,
    PartRow,
    PartTask,
    TerminalJobState,
    UsedSlotsRow,
)

CLAIM = (QUERIES / 'claim.sql').read_text(encoding='utf-8')
PART = (QUERIES / 'part.sql').read_text(encoding='utf-8')
# Сколько живёт аренда части: столько воркер успевает посчитать и продлить её.
LEASE_SECONDS = 6
LEASE = f"clock_timestamp()+interval '{LEASE_SECONDS} seconds'"


def submit(data: object) -> int:
    p: JobParams = validate(data, CAPACITY)
    with connect() as db:
        row: IdRow = one(
            db,
            """INSERT INTO jobs(points,seed,chunk,priority,slots,rank_key)
            VALUES (%(points)s,%(seed)s,%(chunk)s,%(priority)s,%(slots)s,
            extract(epoch from now())-10*%(priority)s) RETURNING id""",
            p,
        )
        job = row['id']
        with db.cursor() as cur:
            cur.executemany(
                'INSERT INTO parts(job,ordinal,points,seed) VALUES(%s,%s,%s,%s)',
                ((job, i, n, s) for i, (n, s) in enumerate(partition(p['points'], p['seed'], p['chunk']))),
            )
    print(f'submitted job={job}', flush=True)
    return job


def terminate(db: DbConnection, job: int, state: TerminalJobState) -> None:
    db.execute('UPDATE jobs SET state=%s,ended=now() WHERE id=%s', (state, job))
    db.execute("UPDATE parts SET state='cancelled' WHERE job=%s AND state IN ('queued','running')", (job,))
    db.execute(
        """UPDATE attempts a SET outcome='cancelled',ended=now() FROM parts p
        WHERE a.part=p.id AND p.job=%s AND a.outcome='active'""",
        (job,),
    )


def cancel(job: int) -> JobState:
    with connect() as db:
        row = db.execute('SELECT state FROM jobs WHERE id=%s FOR UPDATE', (job,)).fetchone()
        if row is None:
            raise KeyError(job)
        state = JobStateRow(state=row['state'])['state']
        if state in ('queued', 'running'):
            terminate(db, job, 'cancelled')
            print(f'cancelled job={job}', flush=True)
            return 'cancelled'
        return state


def pick_part(db: DbConnection, job: int) -> PartRow | None:
    """Первая часть задачи, которую можно взять.

    Часть со состоянием `queued`, у которой уже есть активная попытка,
    пропускается: такая попытка означает, что часть занята. Расхождение
    состояний бывает после сбоя, и раньше оно роняло воркера с
    `UniqueViolation` вместо того, чтобы взять другую часть.
    """
    return cast(PartRow | None, db.execute(sql(PART), (job,)).fetchone())


def claim(worker: str, free: int) -> PartTask | None:
    with connect() as db:
        capacity_row: CapacityRow = one(db, 'SELECT capacity FROM workers WHERE id=%s FOR UPDATE', (worker,))
        capacity = capacity_row['capacity']
        reserved_row: UsedSlotsRow = one(
            db,
            "SELECT coalesce(sum(slots),0) AS used FROM attempts WHERE worker=%s AND outcome='active'",
            (worker,),
        )
        reserved = reserved_row['used']
        free = min(free, capacity - reserved)
        job = db.execute(sql(CLAIM), (free,)).fetchone()
        if job is None:
            return None
        claimed = ClaimedJob(id=job['id'], slots=job['slots'])
        part = pick_part(db, claimed['id'])
        if part is None:
            return None
        attempt_row: IdRow = one(
            db,
            f"""INSERT INTO attempts(part,worker,slots,number,expires)
            SELECT %s,%s,%s,count(*)+1,{LEASE} FROM attempts WHERE part=%s RETURNING id""",
            (part['id'], worker, claimed['slots'], part['id']),
        )
        db.execute("UPDATE parts SET state='running' WHERE id=%s", (part['id'],))
        db.execute("UPDATE jobs SET state='running',started=coalesce(started,now()) WHERE id=%s", (claimed['id'],))
        return cast(PartTask, dict(part, attempt=attempt_row['id'], slots=claimed['slots']))


def finish(
    db: DbConnection, part: PartRef, outcome: AttemptOutcome, hits: int | None = None, detail: str | None = None
) -> bool:
    # All state transitions for a job lock its parent first (including cancellation).
    db.execute('SELECT id FROM jobs WHERE id=%s FOR UPDATE', (part['job'],))
    expiry = '<=' if outcome == 'expired' else '>'
    a = db.execute(
        sql(
            f"""UPDATE attempts SET ended=clock_timestamp(),outcome=%s,detail=%s
        WHERE id=%s AND outcome='active' AND expires {expiry} clock_timestamp() RETURNING number"""
        ),
        (outcome, detail, part['attempt']),
    ).fetchone()
    if a is None:
        return False
    if outcome != 'done':
        last = a['number'] == 3
        db.execute('UPDATE parts SET state=%s WHERE id=%s', ('failed' if last else 'queued', part['id']))
        if last:
            terminate(db, part['job'], 'failed')
    else:
        db.execute("UPDATE parts SET state='done',hits=%s WHERE id=%s", (hits, part['id']))
        db.execute(
            """UPDATE jobs SET state='done',ended=clock_timestamp(),hits=t.total FROM
            (SELECT sum(hits) AS total,bool_and(state='done') AS complete FROM parts WHERE job=%s) t
            WHERE id=%s AND t.complete""",
            (part['job'], part['job']),
        )
    print(f'job={part["job"]} part={part["id"]} attempt={part["attempt"]} outcome={outcome}', flush=True)
    return True


def recover() -> int:
    """Закрыть все просроченные активные попытки, каждую — в своей транзакции.

    Возвращает число закрытых попыток: столько работы появилось заново.
    """
    with connect() as db:
        rows = db.execute(
            """SELECT a.id AS attempt,p.job,p.id FROM attempts a JOIN parts p ON p.id=a.part
            WHERE a.outcome='active' AND a.expires<=clock_timestamp() ORDER BY a.expires"""
        ).fetchall()
    closed = 0
    for row in rows:
        with connect() as db:
            if finish(
                db, PartRef(job=row['job'], id=row['id'], attempt=row['attempt']), 'expired', detail='lease expired'
            ):
                closed += 1
    return closed


def renew(worker: str, attempts: list[int]) -> tuple[list[int], list[int]]:
    """Продлить аренду перечисленных попыток; вернуть (alive, gone).

    Попытка продлевается, только если она принадлежит этому воркеру, ещё
    активна и её аренда не истекла. Всё остальное — `gone`.
    """
    alive: list[int] = []
    gone: list[int] = []
    with connect() as db:
        db.execute('UPDATE workers SET seen=now() WHERE id=%s', (worker,))
        for attempt in attempts:
            row = db.execute(
                f'UPDATE attempts SET expires={LEASE} WHERE id=%s AND worker=%s'
                " AND outcome='active' AND expires>clock_timestamp() RETURNING id",
                (attempt, worker),
            ).fetchone()
            (alive if row else gone).append(attempt)
    return alive, gone
