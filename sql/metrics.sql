SELECT count(*) FILTER(WHERE state='queued') AS queue_length,
 count(*) FILTER(WHERE state='running') AS active_jobs,
 avg(extract(epoch FROM started-created)) AS mean_wait_seconds,
 avg(extract(epoch FROM ended-started)) AS mean_runtime_seconds,
 (SELECT count(*) FROM attempts WHERE number>1) AS retries,
 (SELECT count(*) FROM parts WHERE state='queued') AS queued_parts
FROM jobs
