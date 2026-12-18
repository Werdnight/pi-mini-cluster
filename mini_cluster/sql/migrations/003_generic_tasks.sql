-- jobs: generic task key, normalized params, final result
ALTER TABLE jobs
  ADD COLUMN task text,
  ADD COLUMN params jsonb,
  ADD COLUMN result jsonb;

UPDATE jobs
SET task = 'monte_carlo@1',
    params = jsonb_build_object('points', points, 'seed', seed, 'chunk', chunk),
    result = CASE WHEN state = 'done'
                  THEN jsonb_build_object(
                         'hits', hits,
                         'pi', round(div(8 * hits::numeric * 1000000000000 + points,
                                         2 * points::numeric) / 1000000000000, 12)::text)
             END;

ALTER TABLE jobs
  ALTER COLUMN task SET NOT NULL,
  ALTER COLUMN params SET NOT NULL;
ALTER TABLE jobs DROP COLUMN points, DROP COLUMN seed, DROP COLUMN chunk, DROP COLUMN hits;
ALTER TABLE jobs
  ADD CONSTRAINT jobs_params_object CHECK (jsonb_typeof(params) = 'object'),
  ADD CONSTRAINT jobs_result_object CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
  ADD CONSTRAINT jobs_done_result CHECK ((state = 'done') = (result IS NOT NULL));

-- parts: compute parts plus one finalize step per job
ALTER TABLE parts
  ADD COLUMN kind text,
  ADD COLUMN payload jsonb,
  ADD COLUMN result jsonb;

UPDATE parts
SET kind = 'part',
    payload = jsonb_build_object('points', points, 'seed', seed),
    result = CASE WHEN state = 'done'
                  THEN jsonb_build_object('hits', hits)
             END;

ALTER TABLE parts
  ALTER COLUMN kind SET NOT NULL,
  ALTER COLUMN payload SET NOT NULL;
ALTER TABLE parts DROP COLUMN points, DROP COLUMN seed, DROP COLUMN hits;
-- no IF EXISTS: a missing constraint must fail and roll the migration back
ALTER TABLE parts DROP CONSTRAINT parts_state_check;
ALTER TABLE parts
  ADD CONSTRAINT parts_state_check CHECK (state IN ('queued','running','done','failed','cancelled','blocked')),
  ADD CONSTRAINT parts_kind_check CHECK (kind IN ('part','finalize')),
  ADD CONSTRAINT parts_blocked_only_finalize CHECK (state <> 'blocked' OR kind = 'finalize'),
  ADD CONSTRAINT parts_payload_object CHECK (jsonb_typeof(payload) = 'object'),
  ADD CONSTRAINT parts_result_object CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
  ADD CONSTRAINT parts_done_result CHECK ((state = 'done') = (result IS NOT NULL));

-- workers advertise the task keys they can execute
ALTER TABLE workers ADD COLUMN tasks text[] NOT NULL DEFAULT '{}';

-- backfill the finalize step for existing jobs
INSERT INTO parts (job, ordinal, kind, payload, state, result)
SELECT j.id,
       COALESCE(max(p.ordinal) + 1, 0),
       'finalize',
       '{}'::jsonb,
       CASE j.state
         WHEN 'done' THEN 'done'
         WHEN 'failed' THEN 'cancelled'
         WHEN 'cancelled' THEN 'cancelled'
         ELSE 'blocked'
       END,
       j.result
FROM jobs j
LEFT JOIN parts p ON p.job = j.id
GROUP BY j.id, j.state, j.result;

-- unfinished jobs whose compute parts are all done must not hang in blocked
UPDATE parts f SET state = 'queued'
FROM jobs j
WHERE f.job = j.id AND f.kind = 'finalize' AND f.state = 'blocked'
  AND j.state IN ('queued','running')
  AND NOT EXISTS (SELECT 1 FROM parts p
                  WHERE p.job = j.id AND p.kind = 'part' AND p.state <> 'done');

CREATE UNIQUE INDEX one_finalize ON parts(job) WHERE kind = 'finalize';
CREATE INDEX unfinished_parts ON parts(job) WHERE kind = 'part' AND state <> 'done';
