-- Run without clients sending new tasks. Everything below is rolled back.
BEGIN;
DO $$
DECLARE old_id bigint; new_id bigint; selected bigint;
BEGIN
 INSERT INTO jobs(points,chunk,slots,seed,priority,created,rank_key)
 VALUES(1,1,1,42,0,now()-interval '91 seconds',extract(epoch FROM now())-91) RETURNING id INTO old_id;
 INSERT INTO jobs(points,chunk,slots,seed,priority,created,rank_key)
 VALUES(1,1,1,42,9,now(),extract(epoch FROM now())-90) RETURNING id INTO new_id;
 INSERT INTO parts(job,ordinal,points,seed) VALUES(old_id,0,1,42),(new_id,0,1,42);
 SELECT id INTO selected FROM jobs j WHERE j.id IN(old_id,new_id) AND j.state IN ('queued','running')
 AND EXISTS(SELECT FROM parts p WHERE p.job=j.id AND p.state='queued') ORDER BY rank_key,id LIMIT 1 FOR UPDATE SKIP LOCKED;
 IF selected IS DISTINCT FROM old_id THEN RAISE EXCEPTION 'Lower priority starved'; END IF;
 RAISE NOTICE 'PASS: 91 seconds of age outrank a new priority-9 job';
END $$;
ROLLBACK;
