from typing import Any, cast

from psycopg.types.json import Jsonb

from mini_cluster import config
from mini_cluster.db import CAPACITY, QUERIES, DbConnection, connect, one, sql
from mini_cluster.tasks import get_task
from mini_cluster.types import (
    AttemptOutcome,
    CapacityRow,
    ClaimedJob,
    IdRow,
    JobState,
    JobStateRow,
    PartKind,
    PartKindRow,
    PartRef,
    PartRow,
    PartTask,
    TerminalJobState,
    UnfinishedRow,
    UsedSlotsRow,
)
from mini_cluster.validation import (
    json_size,
    parse_job_request,
    truncate_detail,
    validate_json_object,
)

CLAIM = (QUERIES / 'claim.sql').read_text(encoding='utf-8')
LEASE = "clock_timestamp()+interval '6 seconds'"


def submit(data: object) -> int:
    task_key, raw_params, priority, slots = parse_job_request(data, CAPACITY)
    task = get_task(task_key)
    params = task.validate(raw_params)
    if not isinstance(params, dict):
        raise ValueError('task validate must return a JSON object')
    validate_json_object(params, config.MAX_PARAMS_BYTES)

    part_payloads: list[dict[str, Any]] = []
    total_payload_bytes = 0
    for payload in task.split(params):
        if len(part_payloads) >= config.MAX_PARTS:
            raise ValueError(f'At most {config.MAX_PARTS} parts')
        if not isinstance(payload, dict):
            raise ValueError('task split must yield JSON objects')
        validate_json_object(payload, config.MAX_PAYLOAD_BYTES)
        total_payload_bytes += json_size(payload)
        if total_payload_bytes > config.MAX_TOTAL_PAYLOAD_BYTES:
            raise ValueError(f'Total payload exceeds {config.MAX_TOTAL_PAYLOAD_BYTES} bytes')
        part_payloads.append(payload)
    if not part_payloads:
        raise ValueError('task split returned no parts')

    with connect() as db:
        row: IdRow = one(
            db,
            """INSERT INTO jobs(task,params,priority,slots,rank_key)
            VALUES (%(task)s,%(params)s,%(priority)s,%(slots)s,
            extract(epoch from now())-10*%(priority)s) RETURNING id""",
            {
                'task': task_key,
                'params': Jsonb(params),
                'priority': priority,
                'slots': slots,
            },
        )
        job = row['id']
        with db.cursor() as cur:
            cur.executemany(
                'INSERT INTO parts(job,ordinal,kind,payload) VALUES(%s,%s,%s,%s)',
                ((job, i, 'part', Jsonb(payload)) for i, payload in enumerate(part_payloads)),
            )
            cur.execute(
                "INSERT INTO parts(job,ordinal,kind,payload,state) VALUES(%s,%s,'finalize',%s,'blocked')",
                (job, len(part_payloads), Jsonb({})),
            )
    print(f'submitted job={job} task={task_key} parts={len(part_payloads)}', flush=True)
    return job


def terminate(db: DbConnection, job: int, state: TerminalJobState) -> None:
    cur = db.execute(
        "UPDATE jobs SET state=%s, ended=clock_timestamp() WHERE id=%s AND state IN ('queued','running')",
        (state, job),
    )
    if cur.rowcount == 0:
        return
    db.execute(
        "UPDATE parts SET state='cancelled' WHERE job=%s AND state IN ('blocked','queued','running')",
        (job,),
    )
    db.execute(
        """UPDATE attempts a SET outcome='cancelled', ended=clock_timestamp()
        FROM parts p WHERE a.part=p.id AND p.job=%s AND a.outcome='active'""",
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
        capacity_row: CapacityRow = one(db, 'SELECT capacity,tasks FROM workers WHERE id=%s FOR UPDATE', (worker,))
        capacity = capacity_row['capacity']
        tasks = capacity_row['tasks']
        if not tasks:
            return None
        reserved_row: UsedSlotsRow = one(
            db,
            "SELECT coalesce(sum(slots),0) AS used FROM attempts WHERE worker=%s AND outcome='active'",
            (worker,),
        )
        reserved = reserved_row['used']
        free = min(free, capacity - reserved)
        if free <= 0:
            return None
        job = db.execute(sql(CLAIM), (tasks, free)).fetchone()
        if job is None:
            return None
        claimed = ClaimedJob(
            id=job['id'],
            slots=job['slots'],
            task=job['task'],
            params=job['params'],
        )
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
        db.execute(
            "UPDATE jobs SET state='running',started=coalesce(started,clock_timestamp()) WHERE id=%s",
            (claimed['id'],),
        )
        return cast(
            PartTask,
            dict(
                part,
                attempt=attempt_row['id'],
                slots=claimed['slots'],
                task=claimed['task'],
                params=claimed['params'],
            ),
        )


def finish(
    db: DbConnection,
    part: PartRef,
    outcome: AttemptOutcome,
    result: dict[str, Any] | None = None,
    detail: str | None = None,
) -> bool:
    # All state transitions for a job lock its parent first (including cancellation).
    db.execute('SELECT id FROM jobs WHERE id=%s FOR UPDATE', (part['job'],))
    kind_row: PartKindRow = one(db, 'SELECT kind FROM parts WHERE id=%s', (part['id'],))
    kind: PartKind = kind_row['kind']
    if outcome == 'done':
        if result is None or not isinstance(result, dict):
            raise ValueError('result: expected JSON object')
        limit = config.MAX_FINAL_RESULT_BYTES if kind == 'finalize' else config.MAX_PART_RESULT_BYTES
        validate_json_object(result, limit)
    detail = truncate_detail(detail)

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
    number = cast(int, a['number'])

    if outcome != 'done':
        last = number == 3
        db.execute('UPDATE parts SET state=%s WHERE id=%s', ('failed' if last else 'queued', part['id']))
        if last:
            terminate(db, part['job'], 'failed')
    else:
        assert result is not None
        db.execute(
            "UPDATE parts SET state='done',result=%s WHERE id=%s",
            (Jsonb(result), part['id']),
        )
        if kind == 'part':
            unfinished: UnfinishedRow = one(
                db,
                """SELECT EXISTS(SELECT 1 FROM parts
                WHERE job=%s AND kind='part' AND state <> 'done') AS unfinished""",
                (part['job'],),
            )
            if not unfinished['unfinished']:
                db.execute(
                    """UPDATE parts SET state='queued'
                    WHERE job=%s AND kind='finalize' AND state='blocked'""",
                    (part['job'],),
                )
        else:
            cur = db.execute(
                """UPDATE jobs SET state='done',result=%s,ended=clock_timestamp()
                WHERE id=%s AND state='running'""",
                (Jsonb(result), part['job']),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f'job {part["job"]}: finalize completion updated {cur.rowcount} rows')
    print(
        f'job={part["job"]} part={part["id"]} attempt={part["attempt"]} kind={kind} outcome={outcome}',
        flush=True,
    )
    return True


def recover() -> None:
    with connect() as db:
        part = db.execute(
            """SELECT p.job,p.id,a.id AS attempt FROM attempts a JOIN parts p ON p.id=a.part
            WHERE a.outcome='active' AND a.expires<=clock_timestamp() ORDER BY a.expires LIMIT 1"""
        ).fetchone()
        if part is not None:
            finish(
                db,
                PartRef(job=part['job'], id=part['id'], attempt=part['attempt']),
                'expired',
                detail='lease expired',
            )
