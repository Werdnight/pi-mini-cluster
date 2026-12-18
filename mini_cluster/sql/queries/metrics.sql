SELECT count(*) FILTER(WHERE state='queued') AS queue_length,
 count(*) FILTER(WHERE state='running') AS active_jobs,
 avg(extract(epoch FROM started-created)) AS mean_wait_seconds,
 avg(extract(epoch FROM ended-started)) AS mean_runtime_seconds,
 (SELECT count(*) FROM attempts WHERE number>1) AS retries,
 (SELECT count(*) FROM parts WHERE state='queued' AND kind='part') AS queued_parts,
 (SELECT count(*) FROM jobs j
  WHERE j.state IN ('queued','running')
    AND EXISTS (SELECT 1 FROM parts p WHERE p.job=j.id AND p.state='queued')
    AND NOT EXISTS (SELECT 1 FROM workers w
                    WHERE w.seen > now() - make_interval(secs => %s)
                      AND j.task = ANY(w.tasks)
                      AND w.capacity >= j.slots)) AS unserved_jobs
FROM jobs
