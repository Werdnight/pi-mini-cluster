CREATE TABLE jobs (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 points bigint NOT NULL CHECK(points BETWEEN 1 AND 10000000000),
 seed bigint NOT NULL CHECK(seed>=0), chunk integer NOT NULL CHECK(chunk>0),
 priority integer NOT NULL CHECK(priority BETWEEN 0 AND 9), slots integer NOT NULL CHECK(slots>0),
 -- Integer ordering key: ten seconds of age compensate for one priority level.
 rank_key double precision NOT NULL,
 state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','done','failed','cancelled')),
 created timestamptz NOT NULL DEFAULT now(), started timestamptz, ended timestamptz,
 hits bigint CHECK(hits BETWEEN 0 AND points), CHECK ((state='done')=(hits IS NOT NULL))
);
CREATE TABLE workers (id text PRIMARY KEY, capacity integer NOT NULL CHECK(capacity>0), seen timestamptz NOT NULL DEFAULT now());
CREATE TABLE parts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, job bigint NOT NULL REFERENCES jobs,
 ordinal integer NOT NULL CHECK(ordinal>=0), points integer NOT NULL CHECK(points>0), seed bigint NOT NULL CHECK(seed>=0),
 state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','done','failed','cancelled')),
 hits integer CHECK(hits BETWEEN 0 AND points), UNIQUE(job, ordinal), CHECK ((state='done')=(hits IS NOT NULL))
);
CREATE TABLE attempts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, part bigint NOT NULL REFERENCES parts, worker text NOT NULL REFERENCES workers,
 number smallint NOT NULL CHECK(number BETWEEN 1 AND 3), slots integer NOT NULL CHECK(slots>0),
 started timestamptz NOT NULL DEFAULT now(), expires timestamptz NOT NULL, ended timestamptz,
 outcome text NOT NULL DEFAULT 'active' CHECK(outcome IN ('active','done','expired','cancelled','failed')),
 detail text, UNIQUE(part,number), CHECK((outcome='active')=(ended IS NULL))
);
CREATE UNIQUE INDEX one_active_attempt ON attempts(part) WHERE outcome='active';
CREATE INDEX expired_attempts ON attempts(expires) WHERE outcome='active';
CREATE INDEX available_parts ON parts(job,ordinal) WHERE state='queued';
