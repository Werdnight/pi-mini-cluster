select 'jobs',count(*),md5(string_agg(j::text,',' order by id)) from jobs j
union all select 'pieces',count(*),md5(string_agg(p::text,',' order by job,idx)) from pieces p
union all select 'workers',count(*),md5(string_agg(w::text,',' order by id)) from workers w
union all select 'attempts',count(*),md5(string_agg(a::text,',' order by job,idx,token)) from attempts a;
