SELECT j.* FROM jobs j
WHERE j.state IN ('queued','running') AND j.task = ANY(%s::text[]) AND j.slots <= %s
AND EXISTS (SELECT FROM parts p WHERE p.job=j.id AND p.state='queued')
ORDER BY j.rank_key,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
