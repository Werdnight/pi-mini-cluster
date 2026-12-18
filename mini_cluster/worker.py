from __future__ import annotations

import multiprocessing as mp
import socket
import sys
import time
from multiprocessing.connection import _ConnectionBase
from typing import Any

from mini_cluster.db import CAPACITY, connect
from mini_cluster.model import count_hits
from mini_cluster.scheduler import LEASE, claim, finish, recover
from mini_cluster.types import PartTask

WORKER = socket.gethostname()


def compute(pipe: _ConnectionBase[Any, Any], points: int, seed: int) -> None:
    try:
        pipe.send(count_hits(points, seed))
    finally:
        pipe.close()


def run() -> None:
    active: dict[int, tuple[PartTask, mp.Process, _ConnectionBase[Any, Any]]] = {}
    with connect() as db:
        db.execute(
            'INSERT INTO workers(id,capacity) VALUES(%s,%s) ON CONFLICT(id) DO UPDATE SET capacity=excluded.capacity,seen=now()',
            (WORKER, CAPACITY),
        )
    while True:
        recover()
        with connect() as db:
            db.execute('UPDATE workers SET seen=now() WHERE id=%s', (WORKER,))
        for token, (part, proc, pipe) in list(active.items()):
            with connect() as db:
                if not proc.is_alive():
                    if proc.exitcode == 0 and pipe.poll():
                        finish(db, part, 'done', pipe.recv())
                    else:
                        finish(db, part, 'failed', detail=f'exit {proc.exitcode}')
                elif db.execute(
                    f"UPDATE attempts SET expires={LEASE} WHERE id=%s AND outcome='active' AND expires>clock_timestamp() RETURNING id",
                    (token,),
                ).fetchone():
                    continue
                else:
                    proc.terminate()
            proc.join()
            pipe.close()
            del active[token]
        free = CAPACITY - sum(part['slots'] for part, _, _ in active.values())
        while free and (part := claim(WORKER, free)):
            pipe, sender = mp.Pipe(duplex=False)
            proc = mp.Process(target=compute, args=(sender, part['points'], part['seed']), daemon=True)
            proc.start()
            sender.close()
            active[part['attempt']] = part, proc, pipe
            free -= part['slots']
            print(
                f'worker={WORKER} job={part["job"]} part={part["id"]} attempt={part["attempt"]} free_slots={free}',
                flush=True,
            )
        time.sleep(0.10)


if __name__ == '__main__':
    if sys.argv[1:] == ['health']:
        with connect() as db:
            ok = db.execute("SELECT FROM workers WHERE id=%s AND seen>now()-interval '6 seconds'", (WORKER,)).fetchone()
            sys.exit(int(ok is None))
    run()
