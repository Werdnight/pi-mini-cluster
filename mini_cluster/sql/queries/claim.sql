SELECT j.* FROM jobs j
WHERE j.state IN ('queued','running') AND j.slots <= %s
AND EXISTS (
  SELECT FROM parts p
  WHERE p.job=j.id AND p.state='queued'
  AND NOT EXISTS (SELECT FROM attempts a WHERE a.part=p.id AND a.outcome='active')
)
ORDER BY j.rank_key,j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
