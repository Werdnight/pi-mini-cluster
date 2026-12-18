-- Run in a disposable copy. DDL is rolled back, but takes an exclusive lock.
begin;
truncate jobs cascade;
insert into jobs(id,kind,params,parts,priority,slots,state,ended)
select i,'pi','{"seed":42,"points":100}',1,i%3,1,
 case when i%10=0 then 'queued' else 'cancelled' end,
 case when i%10<>0 then now() end from generate_series(1,100000) i;
insert into pieces(job,idx,input) select id,0,params from jobs;
drop index queue;
analyze jobs;
analyze pieces;
prepare claim(int) as :claim;
explain(analyze,buffers) execute claim(4);
create index queue on jobs(((created at time zone 'UTC')-priority*interval '30 seconds'),id) where state in ('queued','running');
analyze jobs;
explain(analyze,buffers) execute claim(4);
rollback;
