from core import cfg, log, TASKS
from repository import Repository


async def claim(repo: Repository, worker: str, free: int):
    async with repo.transaction() as tx:
        # Do not let small newcomers indefinitely consume slots needed by the queue head.
        row = await tx.find_claimable_job(cfg.cpu_slots)
        if not row or row["slots"] > free:
            return None
        job = row["id"]
        piece = await tx.reserve_piece(job)
        await tx.mark_job_running(job)
        await tx.create_attempt(job, piece["idx"], piece["tries"], worker, cfg.lease)
        log.info(
            "job=%s part=%s attempt=%s worker=%s slots=%s",
            job,
            piece["idx"],
            piece["tries"],
            worker,
            row["slots"],
        )
        return dict(**row, **piece)


async def stop(repo: Repository, job: int, state: str = "cancelled"):
    # Caller owns the job row lock. Completed pieces remain for diagnostics.
    await repo.stop_job(job, state)
    log.info("job=%s %s", job, state)


async def finish(repo: Repository, job: int, idx: int, token: int, output=None, error=None, reap=False):
    async with repo.transaction() as tx:
        kind = await tx.lock_running_job(job)
        if not kind:
            return
        live = await tx.lock_attempt(job, idx, token)
        if live is None or (live and reap):
            return
        state = "expired" if not live else "failed" if error is not None else "done"
        if state != "done":
            output = None
        await tx.release_piece(job, idx, token, output)
        if state == "done":
            if not await tx.has_pending_pieces(job):
                outputs = await tx.piece_outputs(job)
                try:
                    result = TASKS[kind].merge(outputs)
                except Exception as exc:
                    state, error = "failed", str(exc)
                    await tx.clear_piece_output(job, idx)
                else:
                    await tx.complete_job(job, result)
        await tx.finish_attempt(job, idx, token, state, error)
        log.info("job=%s part=%s attempt=%s %s %s", job, idx, token, state, error or "")
        if state != "done" and token >= cfg.max_tries:
            await stop(tx, job, "failed")


async def recover(repo: Repository):
    for attempt in await repo.expired_attempts():
        await finish(repo, attempt["job"], attempt["idx"], attempt["token"], reap=True)
