CREATE INDEX ready_jobs ON jobs(rank_key,id) WHERE state IN ('queued','running');
