select id,kind,slots from jobs j
where state in ('queued','running') and slots <= $1
and exists(select from pieces p where p.job=j.id and p.output is null and not p.active)
order by (created at time zone 'UTC')-priority*interval '30 seconds', id
limit 1 for update of j skip locked
