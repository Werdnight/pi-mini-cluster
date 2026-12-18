"""Backup to a separate disposable PostgreSQL; analyze plans there only."""

import os
import secrets
import subprocess
import tempfile
import time
import uuid

from mini_cluster import db as cluster_db
from tests.integration.demo import OUT, cmd


def main() -> None:
    db = cmd('docker', 'compose', 'ps', '-q', 'db')
    target = 'pi-restore-' + uuid.uuid4().hex[:12]
    env = dict(os.environ, POSTGRES_PASSWORD=secrets.token_urlsafe(32))
    cmd(
        'docker',
        'run',
        '--rm',
        '-d',
        '--name',
        target,
        '--tmpfs',
        '/var/lib/postgresql/data',
        '-e',
        'POSTGRES_PASSWORD',
        '-e',
        'POSTGRES_USER=cluster',
        '-e',
        'POSTGRES_DB=cluster',
        'postgres:17-alpine',
        env=env,
    )
    psql = ['psql', '-X', '-v', 'ON_ERROR_STOP=1', '-U', 'cluster', '-d', 'cluster', '-At']

    def sql(container: str, query: str) -> str:
        return cmd('docker', 'exec', '-i', container, *psql, input=query)

    try:
        for _ in range(60):
            if (
                subprocess.run(
                    ['docker', 'exec', target, 'pg_isready', '-h', '127.0.0.1', '-U', 'cluster'],
                    stdout=subprocess.DEVNULL,
                ).returncode
                == 0
            ):
                break
            time.sleep(0.5)
        assert sql(target, "SELECT to_regclass('jobs') IS NULL") == 't'
        fingerprint = "SELECT count(*),md5(string_agg(to_jsonb(t)::text,',' ORDER BY id)) FROM {} t;"
        query = '\n'.join(fingerprint.format(t) for t in ('jobs', 'parts', 'attempts'))
        before = sql(db, query)
        assert int(before.split('|')[0]) > 0
        with tempfile.TemporaryFile() as dump:
            subprocess.run(
                ['docker', 'exec', db, 'pg_dump', '-Fc', '-U', 'cluster', 'cluster'], stdout=dump, check=True
            )
            dump.seek(0)
            subprocess.run(
                ['docker', 'exec', '-i', target, 'pg_restore', '-e', '-U', 'cluster', '-d', 'cluster'],
                stdin=dump,
                check=True,
            )
        after = sql(target, query)
        assert before == after
        (OUT / 'restore.txt').write_text(
            f'Empty target verified: {target}\nSource (jobs, parts, attempts):\n{before}\nRestored:\n{after}\n',
            encoding='utf-8',
        )
        claim_sql = (cluster_db.QUERIES / 'claim.sql').read_text(encoding='utf-8').strip()
        claim = claim_sql.replace('%s', "ARRAY['monte_carlo@1']", 1).replace('%s', '2', 1)
        index_sql = (cluster_db.MIGRATIONS / '002_queue_index.sql').read_text(encoding='utf-8')
        plans = sql(
            target,
            """BEGIN;
          TRUNCATE attempts,parts,jobs RESTART IDENTITY;
          INSERT INTO jobs(task,params,priority,slots,rank_key,state,result)
          SELECT 'monte_carlo@1','{}'::jsonb,i%10,1,i-10*(i%10),
          CASE WHEN i%1000=0 THEN 'queued' ELSE 'done' END,
          CASE WHEN i%1000<>0 THEN '{"hits":78}'::jsonb END FROM generate_series(1,100000) i;
          INSERT INTO parts(job,ordinal,kind,payload,state,result)
          SELECT id,0,'part','{"points":100,"seed":1}'::jsonb,
          CASE WHEN state='queued' THEN 'queued' ELSE 'done' END,
          CASE WHEN state='done' THEN '{"hits":78}'::jsonb END FROM jobs;
          ANALYZE jobs; ANALYZE parts; DROP INDEX ready_jobs;
          SELECT 'BEFORE'; EXPLAIN (ANALYZE,BUFFERS) """
            + claim
            + ';\n'
            + index_sql
            + "\nSELECT 'AFTER'; EXPLAIN (ANALYZE,BUFFERS) "
            + claim
            + '; ROLLBACK;',
        )
        (OUT / 'plans.txt').write_text(plans, encoding='utf-8')
        print('PASS: independent restore and 100000-job plans')
    finally:
        cmd('docker', 'rm', '-f', target)


if __name__ == '__main__':
    main()
