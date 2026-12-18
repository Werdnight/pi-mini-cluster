-- Run without clients sending new tasks. Everything below is rolled back.
BEGIN;
DO $$
DECLARE old_id bigint; new_id bigint; selected bigint;
BEGIN
 INSERT INTO jobs(task,params,priority,slots,created,rank_key)
 VALUES('monte_carlo@1','{}'::jsonb,0,1,now()-interval '91 seconds',extract(epoch FROM now())-91) RETURNING id INTO old_id;
 INSERT INTO jobs(task,params,priority,slots,created,rank_key)
 VALUES('monte_carlo@1','{}'::jsonb,9,1,now(),extract(epoch FROM now())-90) RETURNING id INTO new_id;
 INSERT INTO parts(job,ordinal,kind,payload)
 VALUES(old_id,0,'part','{}'::jsonb),(new_id,0,'part','{}'::jsonb);
 SELECT id INTO selected FROM jobs j WHERE j.id IN(old_id,new_id) AND j.state IN ('queued','running')
 AND j.task = ANY(ARRAY['monte_carlo@1'])
 AND EXISTS(SELECT FROM parts p WHERE p.job=j.id AND p.state='queued') ORDER BY rank_key,id LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF selected IS DISTINCT FROM old_id THEN RAISE EXCEPTION 'Lower priority starved'; END IF;
 RAISE NOTICE 'PASS: 91 seconds of age outrank a new priority-9 job';
END $$;
ROLLBACK;
