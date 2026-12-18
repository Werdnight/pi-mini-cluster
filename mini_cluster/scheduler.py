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
LEASE = "clock_timestamp()+interval '6 seconds'"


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
        part: PartRow = one(
            db,
            "SELECT * FROM parts WHERE job=%s AND state='queued' ORDER BY ordinal LIMIT 1",
            (claimed['id'],),
        )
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


def recover() -> None:
    with connect() as db:
        part = db.execute("""SELECT p.job,p.id,a.id AS attempt FROM attempts a JOIN parts p ON p.id=a.part
            WHERE a.outcome='active' AND a.expires<=clock_timestamp() ORDER BY a.expires LIMIT 1""").fetchone()
        if part is not None:
            finish(
                db,
                PartRef(job=part['job'], id=part['id'], attempt=part['attempt']),
                'expired',
                detail='lease expired',
            )
