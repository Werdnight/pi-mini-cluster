select state,count(*) from jobs group by state;
select avg(ended-started) as average_duration,
       count(*) filter(where state='failed')::numeric/nullif(count(*),0) as failure_rate from jobs;
select worker,count(distinct job) as successful_jobs_contributed_to,count(*) as completed_parts
from attempts join jobs on jobs.id=attempts.job where outcome='done' and state='done' group by worker;
select job,idx,token,worker,started,ended,outcome,error from attempts order by started desc limit 50;
