"""Run inside API container: rollback-only, isolated fixture invisible to workers."""

from typing import Any, TypedDict

from mini_cluster.db import connect, one
from mini_cluster.scheduler import finish
from mini_cluster.types import IdRow, PartRef


class NewPartRow(TypedDict):
    id: int
    job: int


class JobResultRow(TypedDict):
    state: str
    result: dict[str, Any] | None


class CountRow(TypedDict):
    n: int


with connect() as db:
    db.execute("INSERT INTO workers(id,capacity,tasks) VALUES('fencing-test',2,ARRAY['monte_carlo@1'])")
    job_row: IdRow = one(
        db,
        """INSERT INTO jobs(task,params,slots,priority,rank_key,state)
        VALUES('monte_carlo@1','{}'::jsonb,1,1,1,'running') RETURNING id""",
    )
    job = job_row['id']
    new_part: NewPartRow = one(
        db,
        """INSERT INTO parts(job,ordinal,kind,payload,state)
        VALUES(%s,0,'part','{"points":10,"seed":1}'::jsonb,'running') RETURNING id,job""",
        (job,),
    )
    part = PartRef(job=new_part['job'], id=new_part['id'], attempt=0)

    def attempt(number: int, expired: bool) -> int:
        row: IdRow = one(
            db,
            """INSERT INTO attempts(part,worker,slots,number,expires) VALUES(%s,'fencing-test',1,%s,
          clock_timestamp()+%s*interval '1 minute') RETURNING id""",
            (part['id'], number, -1 if expired else 1),
        )
        return row['id']

    part['attempt'] = attempt(1, True)
    assert not finish(db, part, 'done', {'hits': 9})
    assert finish(db, part, 'expired')
    old = PartRef(job=part['job'], id=part['id'], attempt=part['attempt'])
    for num in (2, 3):
        db.execute("UPDATE parts SET state='running' WHERE id=%s", (part['id'],))
        part['attempt'] = attempt(num, False)
        assert not finish(db, old, 'done', {'hits': 9})
        assert finish(db, part, 'failed', detail='injected child failure')
    row: JobResultRow = one(db, 'SELECT state,result FROM jobs WHERE id=%s', (job,))
    assert row == {'state': 'failed', 'result': None}
    count: CountRow = one(db, 'SELECT count(*) n FROM attempts WHERE part=%s', (part['id'],))
    assert count['n'] == 3
    db.rollback()
print('PASS: expired and superseded tokens rejected; third failure terminal; no result')
