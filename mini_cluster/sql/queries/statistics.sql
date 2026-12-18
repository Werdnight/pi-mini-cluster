SELECT state,count(*) FROM jobs GROUP BY state ORDER BY state;
SELECT avg(ended-started) AS mean_success_duration FROM jobs WHERE state='done';
SELECT count(*) FILTER(WHERE state='failed')::numeric / nullif(count(*),0) AS failed_share_all FROM jobs;
-- Shared jobs count once per contributing worker; the column is not additive across workers.
SELECT w.id, count(DISTINCT j.id) AS completed_jobs, count(j.id) AS completed_parts
FROM workers w LEFT JOIN attempts a ON a.worker=w.id AND a.outcome='done'
LEFT JOIN parts p ON p.id=a.part AND p.kind='part' LEFT JOIN jobs j ON j.id=p.job AND j.state='done'
GROUP BY w.id ORDER BY w.id;
