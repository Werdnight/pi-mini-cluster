create table jobs(
 id bigserial primary key, kind text not null, params jsonb not null,
 parts int not null check(parts between 1 and 1000),
 priority int not null check(priority between 0 and 2), slots int not null check(slots between 1 and 32),
 state text not null default 'queued' check(state in ('queued','running','done','failed','cancelled')),
 created timestamptz not null default now(), started timestamptz, ended timestamptz, result jsonb,
 check((state='done')=(result is not null)), check((state in ('done','failed','cancelled'))=(ended is not null)),
 check(kind<>'pi' or (params ?& array['points','seed'] and (params->>'points')::bigint between parts and 100000000000 and (params->>'seed')::bigint between 0 and 4294967295))
);
create table workers(id text primary key, capacity int not null check(capacity>0), heartbeat timestamptz not null default now());
create table pieces(
 job bigint references jobs on delete cascade, idx int check(idx>=0), input jsonb not null,
 output jsonb, tries int not null default 0 check(tries>=0), active boolean not null default false,
 primary key(job,idx), check(not active or output is null)
);
create table attempts(
 job bigint, idx int, token int check(token>0), worker text not null references workers,
 started timestamptz not null default now(), expires timestamptz not null, ended timestamptz,
 outcome text not null default 'running' check(outcome in ('running','done','failed','expired','cancelled')),
 error text, primary key(job,idx,token), foreign key(job,idx) references pieces on delete cascade,
 check((outcome='running')=(ended is null))
);
create unique index single_active on attempts(job,idx) where ended is null;
create index expired on attempts(expires) where ended is null;
create index by_worker on attempts(worker) where ended is null;
create index ready on pieces(job,idx) where output is null and not active;
create index recent on jobs(created desc);
create index queue on jobs(((created at time zone 'UTC')-priority*interval '30 seconds'),id) where state in ('queued','running');
