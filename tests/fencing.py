"""Run inside API container: rollback-only, isolated fixture invisible to workers."""

from db import connect, one
from scheduler import finish

with connect() as db:
    db.execute("INSERT INTO workers(id,capacity) VALUES('fencing-test',2)")
    job = one(
        db,
        "INSERT INTO jobs(points,chunk,slots,seed,priority,rank_key,state) VALUES(10,10,1,1,1,1,'running') RETURNING id",
    )['id']
    part = one(
        db,
        "INSERT INTO parts(job,ordinal,points,seed,state) VALUES(%s,0,10,1,'running') RETURNING id,job",
        (job,),
    )

    def attempt(number, expired):
        return one(
            db,
            """INSERT INTO attempts(part,worker,slots,number,expires) VALUES(%s,'fencing-test',1,%s,
          clock_timestamp()+%s*interval '1 minute') RETURNING id""",
            (part['id'], number, -1 if expired else 1),
        )['id']

    part['attempt'] = attempt(1, True)
    assert not finish(db, part, 'done', 9)
    assert finish(db, part, 'expired')
    old = dict(part)
    for num in (2, 3):
        db.execute("UPDATE parts SET state='running' WHERE id=%s", (part['id'],))
        part['attempt'] = attempt(num, False)
        assert not finish(db, old, 'done', 9)
        assert finish(db, part, 'failed', detail='injected child failure')
    row = one(db, 'SELECT state,hits FROM jobs WHERE id=%s', (job,))
    assert row == {'state': 'failed', 'hits': None}
    assert one(db, 'SELECT count(*) n FROM attempts WHERE part=%s', (part['id'],))['n'] == 3
    db.rollback()
print('PASS: expired and superseded tokens rejected; third failure terminal; no result')
