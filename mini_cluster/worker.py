from __future__ import annotations

import json
import multiprocessing as mp
import os
import shutil
import socket
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass
from multiprocessing.process import BaseProcess
from typing import Any, cast

from mini_cluster import config
from mini_cluster.db import CAPACITY, DbConnection, connect
from mini_cluster.scheduler import LEASE, claim, finish, recover
from mini_cluster.tasks import TASKS, get_task
from mini_cluster.types import AttemptOutcome, PartTask
from mini_cluster.validation import canonical_json, truncate_detail, validate_json_object

WORKER = socket.gethostname()
WORK_PREFIX = f'mc-{WORKER}-'


class _LeaseLost(Exception):
    """The current attempt is no longer active or its lease has expired."""


class _Rejected(Exception):
    """The step cannot be completed because its input violates the task contract."""


@dataclass
class ActiveStep:
    part: PartTask
    proc: BaseProcess
    workdir: str
    output_path: str
    last_renew: float


def _write_atomic(path: str, payload: str) -> None:
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(payload)
    os.replace(tmp, path)


def run_child(task_key: str, input_path: str, output_path: str) -> None:
    """Child process entry point; it never opens a database connection."""
    try:
        with open(input_path, encoding='utf-8') as f:
            request = json.load(f)
        task = get_task(task_key)
        kind = request['kind']
        if kind == 'compute':
            result = task.compute(request['params'], request['part'])
            limit = config.MAX_PART_RESULT_BYTES
        elif kind == 'finalize':
            result = task.finalize(request['params'], request['parts'])
            limit = config.MAX_FINAL_RESULT_BYTES
        else:
            raise ValueError(f'unknown step kind: {kind}')
        if not isinstance(result, dict):
            raise TypeError('task result must be a JSON object')
        validate_json_object(result, limit)
        _write_atomic(output_path, canonical_json({'ok': True, 'result': result}))
        sys.exit(0)
    except Exception as exc:
        traceback_text = traceback.format_exc()
        detail = f'{type(exc).__name__}: {exc}'
        payload = canonical_json(
            {
                'ok': False,
                'error': detail[:4000],
                'traceback': traceback_text[:4000],
            }
        )
        try:
            _write_atomic(output_path, payload)
        except OSError as write_error:
            print(f'worker={WORKER} failed to write child error: {write_error}', file=sys.stderr, flush=True)
        sys.exit(1)


def _register_worker(task_keys: list[str]) -> None:
    with connect() as db:
        db.execute(
            """INSERT INTO workers(id,capacity,tasks) VALUES(%s,%s,%s)
            ON CONFLICT(id) DO UPDATE SET capacity=excluded.capacity,tasks=excluded.tasks,seen=now()""",
            (WORKER, CAPACITY, task_keys),
        )


def _cleanup_orphans() -> None:
    try:
        config.WORK_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(config.WORK_DIR, 0o700)
    except OSError as exc:
        print(f'worker={WORKER} cannot prepare WORK_DIR: {exc}', file=sys.stderr, flush=True)
        return
    now = time.time()
    for entry in config.WORK_DIR.iterdir():
        if not entry.name.startswith(WORK_PREFIX) or entry.is_symlink() or not entry.is_dir():
            continue
        try:
            if now - entry.stat().st_mtime >= config.ORPHAN_TMP_MIN_AGE:
                shutil.rmtree(entry)
        except OSError as exc:
            print(f'worker={WORKER} cannot remove orphan {entry}: {exc}', file=sys.stderr, flush=True)


def _make_workdir() -> str:
    config.WORK_DIR.mkdir(parents=True, exist_ok=True)
    return tempfile.mkdtemp(prefix=WORK_PREFIX, dir=str(config.WORK_DIR))


def _cleanup_dir(path: str) -> None:
    shutil.rmtree(path, ignore_errors=True)


def _touch_seen(db: DbConnection) -> None:
    db.execute('UPDATE workers SET seen=now() WHERE id=%s', (WORKER,))


def _renew_lease(db: DbConnection, attempt: int) -> bool:
    row = db.execute(
        f"""UPDATE attempts SET expires={LEASE}
        WHERE id=%s AND outcome='active' AND expires>clock_timestamp() RETURNING id""",
        (attempt,),
    ).fetchone()
    return row is not None


def _check_lease_and_touch(part: PartTask, last_renew: float, *, force: bool = False) -> float:
    now = time.monotonic()
    if not force and now - last_renew < config.LEASE_RENEW_INTERVAL:
        return last_renew
    with connect() as db:
        _touch_seen(db)
        if not _renew_lease(db, part['attempt']):
            raise _LeaseLost
    return now


def _fail_part(part: PartTask, detail: str) -> None:
    try:
        with connect() as db:
            finish(db, part, 'failed', detail=truncate_detail(detail))
    except Exception as exc:
        print(
            f'worker={WORKER} could not mark attempt={part["attempt"]} failed: {exc}',
            file=sys.stderr,
            flush=True,
        )


def _start_process(part: PartTask, workdir: str, input_path: str, output_path: str, last_renew: float) -> ActiveStep:
    ctx = mp.get_context('spawn')
    proc = ctx.Process(
        target=run_child,
        args=(part['task'], input_path, output_path),
        daemon=True,
    )
    proc.start()
    return ActiveStep(part=part, proc=proc, workdir=workdir, output_path=output_path, last_renew=last_renew)


def _prepare_compute(part: PartTask) -> ActiveStep | None:
    workdir = ''
    try:
        workdir = _make_workdir()
        input_path = os.path.join(workdir, 'input.json')
        output_path = os.path.join(workdir, 'output.json')
        request = {
            'kind': 'compute',
            'task': part['task'],
            'params': part['params'],
            'part': {'ordinal': part['ordinal'], 'payload': part['payload']},
        }
        with open(input_path, 'w', encoding='utf-8') as f:
            f.write(canonical_json(request))
        return _start_process(part, workdir, input_path, output_path, time.monotonic())
    except Exception as exc:
        if workdir:
            _cleanup_dir(workdir)
        _fail_part(part, f'compute start error: {type(exc).__name__}: {exc}')
        return None


def _stream_finalize_input(part: PartTask, input_path: str) -> float:
    expected = part['ordinal']
    with connect() as db:
        db.execute("SET LOCAL statement_timeout = '3s'")
        stats = db.execute(
            """SELECT count(*) AS n,
            coalesce(bool_and(p.state='done' AND p.result IS NOT NULL), true) AS complete
            FROM parts p WHERE p.job=%s AND p.kind='part'""",
            (part['job'],),
        ).fetchone()
    if stats is None or stats['n'] != expected or not stats['complete']:
        raise _Rejected(f'finalize input is incomplete: expected {expected} done parts')

    last_renew = time.monotonic()
    payload_bytes = 0
    result_bytes = 0
    file_bytes = 0
    count = 0
    last_ordinal = -1
    prefix = (
        '{"kind":"finalize","task":'
        + canonical_json(part['task'])
        + ',"params":'
        + canonical_json(part['params'])
        + ',"parts":['
    )
    with open(input_path, 'wb') as f:

        def write(text: str) -> None:
            nonlocal file_bytes
            data = text.encode('utf-8')
            f.write(data)
            file_bytes += len(data)

        write(prefix)
        while True:
            if time.monotonic() - last_renew >= config.LEASE_RENEW_INTERVAL:
                last_renew = _check_lease_and_touch(part, last_renew, force=True)
            with connect() as db:
                db.execute("SET LOCAL statement_timeout = '3s'")
                rows = db.execute(
                    """SELECT ordinal,payload,result FROM parts
                    WHERE job=%s AND kind='part' AND ordinal > %s
                    ORDER BY ordinal LIMIT %s""",
                    (part['job'], last_ordinal, config.FINALIZE_BATCH_ROWS),
                ).fetchall()
            if not rows:
                break
            for row in rows:
                ordinal = cast(int, row['ordinal'])
                if ordinal != last_ordinal + 1:
                    raise _Rejected(f'finalize input has ordinal gap: expected {last_ordinal + 1}, got {ordinal}')
                payload_text = canonical_json(row['payload'])
                result_text = canonical_json(row['result'])
                payload_bytes += len(payload_text.encode('utf-8'))
                result_bytes += len(result_text.encode('utf-8'))
                if payload_bytes > config.MAX_TOTAL_PAYLOAD_BYTES:
                    raise _Rejected('total payload exceeds limit')
                if result_bytes > config.MAX_TOTAL_RESULT_BYTES:
                    raise _Rejected('total result exceeds limit')
                separator = ',' if count else ''
                item = (
                    separator
                    + '{"ordinal":'
                    + str(ordinal)
                    + ',"payload":'
                    + payload_text
                    + ',"result":'
                    + result_text
                    + '}'
                )
                write(item)
                count += 1
                last_ordinal = ordinal
                if file_bytes > config.MAX_FINALIZE_INPUT_BYTES:
                    raise _Rejected('finalize input exceeds limit')
        write(']}')
    if count != expected:
        raise _Rejected(f'finalize input has {count} parts; expected {expected}')
    if os.stat(input_path).st_size > config.MAX_FINALIZE_INPUT_BYTES:
        raise _Rejected('finalize input file exceeds limit')
    return _check_lease_and_touch(part, last_renew, force=True)


def _prepare_finalize(part: PartTask) -> ActiveStep | None:
    workdir = ''
    try:
        workdir = _make_workdir()
        input_path = os.path.join(workdir, 'input.json')
        output_path = os.path.join(workdir, 'output.json')
        last_renew = _stream_finalize_input(part, input_path)
        return _start_process(part, workdir, input_path, output_path, last_renew)
    except _Rejected as exc:
        if workdir:
            _cleanup_dir(workdir)
        _fail_part(part, f'finalize rejected: {exc}')
        return None
    except _LeaseLost:
        if workdir:
            _cleanup_dir(workdir)
        print(
            f'worker={WORKER} finalize attempt={part["attempt"]} lost lease during streaming',
            file=sys.stderr,
            flush=True,
        )
        return None
    except Exception as exc:
        if workdir:
            _cleanup_dir(workdir)
        print(
            f'worker={WORKER} finalize start error attempt={part["attempt"]}: {type(exc).__name__}: {exc}',
            file=sys.stderr,
            flush=True,
        )
        return None


def _read_outcome(step: ActiveStep) -> tuple[AttemptOutcome, dict[str, Any] | None, str | None]:
    proc = step.proc
    exitcode = proc.exitcode
    limit = config.MAX_FINAL_RESULT_BYTES if step.part['kind'] == 'finalize' else config.MAX_PART_RESULT_BYTES
    try:
        size = os.stat(step.output_path).st_size
    except OSError:
        return 'failed', None, truncate_detail(f'child exit {exitcode}: no output')
    if size > limit + 65536:
        return 'failed', None, truncate_detail(f'child output file is {size} bytes; limit {limit}')
    try:
        with open(step.output_path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        return 'failed', None, truncate_detail(f'child exit {exitcode}: invalid output: {exc}')
    if exitcode == 0 and isinstance(data, dict) and data.get('ok') is True:
        result = data.get('result')
        if not isinstance(result, dict):
            return 'failed', None, 'child returned a non-object result'
        try:
            validate_json_object(result, limit)
        except ValueError as exc:
            return 'failed', None, truncate_detail(f'invalid result: {exc}')
        return 'done', result, None
    error = ''
    traceback_text = ''
    if isinstance(data, dict):
        error = str(data.get('error') or '')
        traceback_text = str(data.get('traceback') or '')
    detail = f'exit {exitcode}: {error}\n{traceback_text}'.strip()
    return 'failed', None, truncate_detail(detail)


def _finish_step(step: ActiveStep, outcome: AttemptOutcome, result: dict[str, Any] | None, detail: str | None) -> None:
    try:
        with connect() as db:
            done = finish(db, step.part, outcome, result=result, detail=detail)
        if not done:
            print(
                f'worker={WORKER} stale attempt={step.part["attempt"]} outcome={outcome} ignored',
                flush=True,
            )
    except Exception as exc:
        print(
            f'worker={WORKER} finish error attempt={step.part["attempt"]}: {type(exc).__name__}: {exc}',
            file=sys.stderr,
            flush=True,
        )
        if outcome == 'done':
            try:
                with connect() as db:
                    finish(
                        db,
                        step.part,
                        'failed',
                        detail=truncate_detail(f'finish rejected result: {exc}'),
                    )
            except Exception as fallback_exc:
                print(
                    f'worker={WORKER} fallback finish failed attempt={step.part["attempt"]}: {fallback_exc}',
                    file=sys.stderr,
                    flush=True,
                )


def _process_active(active: dict[int, ActiveStep]) -> None:
    for token, step in list(active.items()):
        try:
            proc = step.proc
            if not proc.is_alive():
                proc.join()
                outcome, result, detail = _read_outcome(step)
                _finish_step(step, outcome, result, detail)
                _cleanup_dir(step.workdir)
                del active[token]
                continue
            with connect() as db:
                _touch_seen(db)
                renewed = _renew_lease(db, token)
            if renewed:
                step.last_renew = time.monotonic()
                continue
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=5)
            if proc.is_alive():
                proc.kill()
                proc.join()
            _cleanup_dir(step.workdir)
            del active[token]
        except Exception as exc:
            print(
                f'worker={WORKER} active step error attempt={token}: {type(exc).__name__}: {exc}',
                file=sys.stderr,
                flush=True,
            )


def _claim_more(active: dict[int, ActiveStep]) -> None:
    free = CAPACITY - sum(step.part['slots'] for step in active.values())
    while free > 0:
        part = claim(WORKER, free)
        if part is None:
            return
        try:
            step = _prepare_finalize(part) if part['kind'] == 'finalize' else _prepare_compute(part)
        except Exception as exc:
            print(
                f'worker={WORKER} claim start error part={part["id"]}: {type(exc).__name__}: {exc}',
                file=sys.stderr,
                flush=True,
            )
            return
        if step is None:
            return
        active[part['attempt']] = step
        free -= part['slots']
        print(
            f'worker={WORKER} job={part["job"]} part={part["id"]} attempt={part["attempt"]} '
            f'kind={part["kind"]} free_slots={free}',
            flush=True,
        )


def run() -> None:
    task_keys = sorted(TASKS)
    _cleanup_orphans()
    active: dict[int, ActiveStep] = {}
    backoff = 0.2
    while True:
        try:
            _register_worker(task_keys)
            break
        except Exception as exc:
            print(f'worker={WORKER} registration error: {exc}', file=sys.stderr, flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 5.0)
    while True:
        try:
            recover()
            with connect() as db:
                _touch_seen(db)
            _process_active(active)
            _claim_more(active)
            backoff = 0.2
        except Exception as exc:
            print(f'worker={WORKER} loop error: {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 5.0)
            continue
        time.sleep(0.10)


if __name__ == '__main__':
    if sys.argv[1:] == ['health']:
        with connect() as db:
            ok = db.execute("SELECT FROM workers WHERE id=%s AND seen>now()-interval '6 seconds'", (WORKER,)).fetchone()
            sys.exit(int(ok is None))
    run()
